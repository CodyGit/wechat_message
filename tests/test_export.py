# date: 2026-12-30 17:58
# author: cody
# description: export 模块测试：JSON / Markdown / HTML 导出结构与 export_chats

from __future__ import annotations

import json
from pathlib import Path

from wechat_message.account import Account, get_account
from wechat_message.client import WeChatClient
from wechat_message.export import export_chats, session_key
from wechat_message.models import Contact, Message, Session


class _FakeAccount:
    name = "Test_abcd"
    wxid = "Test"
    account_dir = Path("/tmp/Test_abcd")


class _FakeClient:
    """只实现 export_chats 用到的最小接口。"""

    def __init__(self):
        self.account = _FakeAccount()
        self.username = "Test"
        self._contacts = {
            "wxid_a": Contact(username="wxid_a", nickname="张三", remark="老张"),
        }
        self._sessions = [
            Session(username="wxid_a", display_name="老张", summary="你好",
                    last_time=1794018189, sort_time=1794018189),
        ]
        self._messages = {
            "wxid_a": [
                Message(local_id=1, server_id=0, shard="message_0.db",
                        username="wxid_a", sender="wxid_a", timestamp=1794018100,
                        type="text", type_code=1, content="你好", raw="你好"),
                Message(local_id=2, server_id=0, shard="message_0.db",
                        username="wxid_a", sender="Test", timestamp=1794018189,
                        type="text", type_code=1, content="在", raw="在",
                        is_self=True),
            ],
        }

    def contacts(self, refresh=False):
        return self._contacts

    def self_contact(self):
        return Contact(username="Test", nickname="我自己")

    def list_sessions(self, limit=None):
        return self._sessions

    def display_name(self, username):
        c = self._contacts.get(username)
        return c.display_name if c else username

    def get_messages(self, username, start=None, end=None):
        return self._messages.get(username, [])


def test_session_key_unique_and_safe():
    k1 = session_key("53795862343@chatroom")
    k2 = session_key("53795862343@chatroom")
    k3 = session_key("wxid_abc")
    assert k1 == k2 and k1 != k3
    assert "/" not in k1 and "\\" not in k1


def test_export_all_formats(tmp_path):
    client = _FakeClient()
    result = export_chats(client, tmp_path, formats=("json", "markdown", "html"),
                          media=False)
    assert result.sessions == 1
    assert result.messages == 2

    # JSON 原始数据
    acc = json.loads((tmp_path / "data" / "account.json").read_text(encoding="utf-8"))
    assert acc["wxid"] == "Test"
    contacts = json.loads((tmp_path / "data" / "contacts.json").read_text(encoding="utf-8"))
    assert contacts["contacts"]["wxid_a"]["display_name"] == "老张"
    sessions = json.loads((tmp_path / "data" / "sessions.json").read_text(encoding="utf-8"))
    assert sessions["sessions"][0]["username"] == "wxid_a"
    key = sessions["sessions"][0]["key"]
    msgs = json.loads((tmp_path / "data" / "messages" / f"{key}.json").read_text(encoding="utf-8"))
    assert len(msgs["messages"]) == 2
    assert msgs["messages"][0]["sender"] == "wxid_a"
    assert msgs["messages"][0]["sender_name"] == "老张"
    assert msgs["messages"][1]["is_self"] is True

    # Markdown
    md = (tmp_path / "markdown" / f"{key}.md").read_text(encoding="utf-8")
    assert "老张" in md and "你好" in md

    # HTML 查看器
    assert (tmp_path / "index.html").is_file()
    assert (tmp_path / "assets" / "app.js").is_file()
    assert (tmp_path / "assets" / "style.css").is_file()
    index_js = (tmp_path / "data" / "index.js").read_text(encoding="utf-8")
    assert "window.__WM_INDEX__" in index_js
    assert '"username": "wxid_a"' in index_js
    msg_js = (tmp_path / "data" / "messages" / f"{key}.js").read_text(encoding="utf-8")
    assert "window.__WM_MESSAGES" in msg_js and "你好" in msg_js


def test_export_only_json(tmp_path):
    client = _FakeClient()
    export_chats(client, tmp_path, formats=("json",), media=False)
    assert (tmp_path / "data" / "sessions.json").is_file()
    assert not (tmp_path / "index.html").exists()
    assert not (tmp_path / "markdown").exists()


def test_markdown_media_links_are_relative_to_markdown_dir(tmp_path):
    client = _FakeClient()
    client._messages["wxid_a"] = [
        Message(local_id=1, server_id=0, shard="message_0.db",
                username="wxid_a", sender="wxid_a", timestamp=1794018100,
                type="image", type_code=3, content="[图片]", raw="",
                media={"kind": "image", "md5": "abc",
                       "path": "media/images/wxid_a/abc.jpg"}),
    ]
    export_chats(client, tmp_path, formats=("markdown",), media=False)
    key = session_key("wxid_a")
    md = (tmp_path / "markdown" / f"{key}.md").read_text(encoding="utf-8")
    assert "![图片](../media/images/wxid_a/abc.jpg)" in md
