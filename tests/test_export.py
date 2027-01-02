# date: 2026-12-30 17:58
# author: cody
# description: export 模块测试：JSON / Markdown / HTML 导出结构与 export_chats

from __future__ import annotations

import json
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest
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
        return [m for m in self._messages.get(username, [])
                if (start is None or m.timestamp >= start) and (end is None or m.timestamp <= end)]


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


def _index(path):
    js = (path / "data/index.js").read_text(encoding="utf-8")
    return json.loads(js.removeprefix("window.__WM_INDEX__ = ").removesuffix(";\n"))


def test_selected_chat_only_contains_visible_names_and_filtered_metadata(tmp_path):
    client = _FakeClient()
    room = "friends@chatroom"
    client._contacts["unrelated"] = Contact("unrelated", remark="通讯录里的私密信息")
    client._contacts["wxid_a"].description = "个人描述"
    client._sessions.append(Session(room, "群聊", is_group=True, draft="没发出去的草稿",
                                    summary="之后的消息", last_sender="unrelated",
                                    last_time=1794018189, sort_time=1794018189))
    first, second = client._messages["wxid_a"]
    client._messages[room] = [replace(first, username=room),
                              replace(second, username=room, content="之后的消息",
                                      raw="之后的消息", sender="unrelated")]
    result = export_chats(client, tmp_path, usernames=[room], media=False, end=first.timestamp)
    assert (result.sessions, result.messages) == (1, 1)
    index = _index(tmp_path)
    contacts = json.loads((tmp_path / "data/contacts.json").read_text(encoding="utf-8"))
    sessions = json.loads((tmp_path / "data/sessions.json").read_text(encoding="utf-8"))
    assert index["contacts"] == contacts["contacts"]
    assert set(contacts["contacts"]) == {room, "wxid_a"}
    assert contacts["contacts"]["wxid_a"] == {"username": "wxid_a", "display_name": "老张"}
    assert index["sessions"] == sessions["sessions"]
    session, = index["sessions"]
    assert "draft" not in session
    assert session["summary"] == first.content
    assert session["last_sender"] == first.sender
    assert session["sort_time"] == session["last_time"] == first.timestamp
    assert session["last_msg_local_id"] == first.local_id
    for path in tmp_path.rglob("*"):
        if path.is_file() and "assets" not in path.parts:
            text = path.read_text(encoding="utf-8")
            for private in ("unrelated", "通讯录里的私密信息", "个人描述", "没发出去的草稿",
                            "之后的消息", "account_dir", "Test_abcd"):
                assert private not in text, path


def test_known_empty_chat_has_no_activity(tmp_path):
    result = export_chats(_FakeClient(), tmp_path, usernames=["wxid_a"], media=False, end=0)
    session, = _index(tmp_path)["sessions"]
    assert result.empty_sessions == 1
    assert not session["summary"] and not session["last_sender"]
    assert session["last_time"] == session["sort_time"] == session["message_count"] == 0


def test_filtered_all_omits_inactive_chats(tmp_path):
    client = _FakeClient()
    client._sessions.append(Session("old_friend", "不在范围内"))
    result = export_chats(client, tmp_path, media=False, start=0)
    assert (result.sessions, result.empty_sessions) == (1, 1)
    index = _index(tmp_path)
    assert set(index["contacts"]) == {"wxid_a"}
    assert [s["username"] for s in index["sessions"]] == ["wxid_a"]
    assert not list(tmp_path.rglob("*old_friend*"))


def test_reuse_refused_and_previous_export_unchanged(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    target = Path("export_out")
    export_chats(_FakeClient(), target, media=False)

    def files():
        return {p: p.read_bytes() for p in target.rglob("*") if p.is_file()}

    original = files()
    with pytest.raises(FileExistsError, match="空目录"):
        export_chats(_FakeClient(), target, media=False, formats=("json",))
    assert files() == original


@pytest.mark.parametrize("users", [["typo"], ["wxid_a", "typo"], [" "], []])
def test_invalid_target_does_not_publish_even_partial_export(tmp_path, users):
    with pytest.raises(ValueError, match="会话"):
        export_chats(_FakeClient(), tmp_path, usernames=users, media=False)
    assert not list(tmp_path.iterdir())


def test_existing_history_outside_session_list_still_works(tmp_path):
    client = _FakeClient()
    client._sessions.clear()
    result = export_chats(client, tmp_path, usernames=["wxid_a", "wxid_a"], media=False)
    assert (result.sessions, result.messages) == (1, 2)


def test_unrelated_file_created_during_export_is_preserved(tmp_path):
    def progress(done, total, label):
        if done == total:
            (tmp_path / "keep.txt").write_bytes(b"keep")
    with pytest.raises(FileExistsError):
        export_chats(_FakeClient(), tmp_path, media=False, progress=progress)
    assert [p.name for p in tmp_path.iterdir()] == ["keep.txt"]
    assert (tmp_path / "keep.txt").read_bytes() == b"keep"


def test_write_failure_cleans_staged_files(tmp_path, monkeypatch):
    def fail(*args):
        raise OSError("写入失败")
    monkeypatch.setattr("wechat_message.export.html.write_index", fail)
    with pytest.raises(OSError, match="写入失败"):
        export_chats(_FakeClient(), tmp_path, media=False)
    assert not list(tmp_path.iterdir())


def test_full_end_date_and_precise_timestamps(tmp_path, monkeypatch):
    times = [datetime(2026, 12, 31), datetime(2026, 12, 31, 12),
             datetime(2026, 12, 31, 23, 59, 59), datetime(2027, 1, 1)]
    rows = [{"create_time": int(t.timestamp())} for t in times]
    stub = SimpleNamespace(username="Test", db=SimpleNamespace(messages=lambda user: rows))
    monkeypatch.setattr("wechat_message.client.parse_message", lambda row, *args: row)
    get = WeChatClient.get_messages
    assert get(stub, "a", start="2026-12-31", end="2026-12-31") == rows[:3]
    for instant in ["2026-12-31 12:00:00", times[1], int(times[1].timestamp())]:
        assert get(stub, "a", end=instant) == rows[:2]
    client = _FakeClient()
    sample = client._messages["wxid_a"][0]
    client._messages["wxid_a"] = [replace(sample, timestamp=r["create_time"]) for r in rows]
    result = export_chats(client, tmp_path, media=False, start="2026-12-31", end="2026-12-31")
    assert result.messages == 3
    assert _index(tmp_path)["sessions"][0]["last_time"] == rows[2]["create_time"]


def test_reversed_range_fails_before_writing(tmp_path):
    with pytest.raises(ValueError, match="起始时间"):
        export_chats(_FakeClient(), tmp_path, media=False, start="2027-01-01", end="2026-12-31")
    assert not list(tmp_path.iterdir())


def test_message_dicts_are_released_between_chats(tmp_path, monkeypatch):
    import gc
    import weakref

    class Row(dict):
        pass

    client = _FakeClient()
    client._sessions.append(Session("next"))
    refs = []
    get_messages = client.get_messages

    def observe(username, **kwargs):
        if username == "next":
            gc.collect()
            assert refs and all(ref() is None for ref in refs)
        return get_messages(username, **kwargs)

    def as_row(message):
        row = Row(original(message))
        refs.append(weakref.ref(row))
        return row

    original = Message.to_dict
    monkeypatch.setattr(Message, "to_dict", as_row)
    monkeypatch.setattr(client, "get_messages", observe)
    export_chats(client, tmp_path, media=False)


def test_legacy_format_writers_accept_complete_dataset(tmp_path):
    from wechat_message.export.html import export_html
    from wechat_message.export.json_export import export_json
    from wechat_message.export.markdown import export_markdown

    client = _FakeClient()
    dataset = {
        "account": {"wxid": "me", "export_time": "2026-05-01"},
        "self": {},
        "contacts": {"wxid_a": {"display_name": "老张"}},
        "sessions": [],
        "messages": {"wxid_a": {"key": "sample", "messages": [
            m.to_dict() for m in client.get_messages("wxid_a")]}},
    }
    for writer in (export_json, export_html, export_markdown):
        writer(tmp_path, dataset)
    assert "老张" in (tmp_path / "markdown/sample.md").read_text(encoding="utf-8")
    assert "你好" in (tmp_path / "data/messages/sample.json").read_text(encoding="utf-8")
    assert "你好" in (tmp_path / "data/messages/sample.js").read_text(encoding="utf-8")


def test_media_and_messages_published_in_same_directory(tmp_path, monkeypatch):
    class FakeMediaExporter:
        def __init__(self, account, db, keys, path, **kwargs):
            self.path = path

        def export_message(self, message):
            if message.media is None:
                return None
            rel = "media/files/test.txt"
            path = self.path / rel
            path.parent.mkdir(parents=True)
            path.write_text("sample", encoding="utf-8")
            message.media["path"] = rel
            return rel

    monkeypatch.setattr("wechat_message.export.MediaExporter", FakeMediaExporter)
    client = _FakeClient()
    client.keys = client.db = None
    first, second = client._messages["wxid_a"]
    client._messages["wxid_a"] = [replace(first, type="file", media={"kind": "file"}), second]
    result = export_chats(client, tmp_path, media=True)
    assert result.media_exported == 1
    data = next((tmp_path / "data/messages").glob("*.json"))
    rel = json.loads(data.read_text(encoding="utf-8"))["messages"][0]["media"]["path"]
    assert (tmp_path / rel).read_text(encoding="utf-8") == "sample"
    assert "../" + rel in next((tmp_path / "markdown").glob("*.md")).read_text(encoding="utf-8")
