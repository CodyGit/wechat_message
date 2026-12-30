# date: 2026-12-30 18:05
# author: cody
# description: 集成测试（默认跳过）：用本机真实微信数据验证账号/密钥/消息/导出

"""真实数据集成测试。

默认跳过；设置环境变量 ``WECHAT_MESSAGE_INTEGRATION=1`` 后在已登录微信的机器上运行。
可配合 ``WECHAT_MESSAGE_ACCOUNT`` / ``WECHAT_MESSAGE_ROOT`` 指定账号与数据目录。
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

pytestmark = pytest.mark.skipif(
    os.environ.get("WECHAT_MESSAGE_INTEGRATION") != "1",
    reason="设置 WECHAT_MESSAGE_INTEGRATION=1 后运行真实数据集成测试",
)


def _client():
    from wechat_message import WeChatClient
    return WeChatClient(
        account=os.environ.get("WECHAT_MESSAGE_ACCOUNT"),
        root=os.environ.get("WECHAT_MESSAGE_ROOT"),
    )


def test_accounts_found():
    from wechat_message.account import list_accounts
    accounts = list_accounts(os.environ.get("WECHAT_MESSAGE_ROOT"))
    assert accounts, "未找到微信账号目录"


def test_keys_and_sessions():
    client = _client()
    assert client.keys.db_keys, "未获取到数据库密钥"
    sessions = client.list_sessions()
    assert sessions, "没有会话"
    # 每个会话都有唯一 username
    names = [s.username for s in sessions]
    assert len(names) == len(set(names))


def test_messages_unique_ids():
    client = _client()
    for s in client.list_sessions()[:5]:
        msgs = client.get_messages(s.username)
        ids = [m.id for m in msgs]
        assert len(ids) == len(set(ids)), f"{s.username} 消息 id 重复"
        for m in msgs:
            if m.sender:
                assert m.sender == m.sender.strip()
            assert m.type


def test_export_smoke(tmp_path):
    client = _client()
    sessions = client.list_sessions()[:3]
    users = [s.username for s in sessions]
    result = client.export(tmp_path, usernames=users, media=True)
    assert result.sessions == len(users)
    assert (tmp_path / "data" / "sessions.json").is_file()
    assert (tmp_path / "index.html").is_file()
    assert (tmp_path / "data" / "index.js").is_file()
    media_dir = tmp_path / "media"
    # 只要真实存在媒体，就应导出到 media/ 目录
    if result.media_exported:
        assert media_dir.is_dir()
