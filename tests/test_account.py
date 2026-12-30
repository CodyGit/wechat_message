# date: 2026-12-30 17:45
# author: cody
# description: account 模块测试：目录布局识别、账号列表、配置路径提取

from __future__ import annotations

from pathlib import Path

from wechat_message.account import (
    find_data_root,
    get_account,
    list_accounts,
    wxid_from_name,
)


def _make_layout(tmp_path: Path, names=("DXdanxing_7beb", "wxid_abc123_236a")):
    root = tmp_path / "xwechat_files"
    for n in names:
        (root / n / "db_storage" / "contact").mkdir(parents=True)
        (root / n / "db_storage" / "contact" / "contact.db").write_bytes(b"x")
        (root / n / "msg").mkdir(parents=True)
    return root


def test_wxid_from_name():
    assert wxid_from_name("DXdanxing_7beb") == "DXdanxing"
    assert wxid_from_name("wxid_abc123_236a") == "wxid_abc123"
    assert wxid_from_name("plain") == "plain"


def test_list_accounts(tmp_path):
    root = _make_layout(tmp_path)
    accounts = list_accounts(root)
    names = {a.name for a in accounts}
    assert names == {"DXdanxing_7beb", "wxid_abc123_236a"}
    a = next(x for x in accounts if x.name == "DXdanxing_7beb")
    assert a.wxid == "DXdanxing"
    assert a.db_dir == root / "DXdanxing_7beb" / "db_storage"
    assert a.msg_dir == root / "DXdanxing_7beb" / "msg"


def test_get_account_by_name_or_wxid(tmp_path):
    root = _make_layout(tmp_path)
    assert get_account("DXdanxing_7beb", root).name == "DXdanxing_7beb"
    assert get_account("wxid_abc123", root).name == "wxid_abc123_236a"


def test_find_data_root_accepts_parent_or_root(tmp_path):
    root = _make_layout(tmp_path)
    assert find_data_root(root) == root
    assert find_data_root(tmp_path) == root  # 传入上级目录也能定位
