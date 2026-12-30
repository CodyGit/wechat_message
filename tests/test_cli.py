# date: 2026-12-30 18:02
# author: cody
# description: CLI 测试：参数解析与 accounts 子命令

from __future__ import annotations

from wechat_message.account import list_accounts
from wechat_message.cli import build_parser, main


def test_parser_defaults():
    parser = build_parser()
    args = parser.parse_args(["export"])
    assert args.command == "export"
    assert args.format == "json,markdown,html"
    assert args.media == "all"
    assert args.output == "wechat_export"


def test_accounts_command(tmp_path, capsys):
    root = tmp_path / "xwechat_files"
    (root / "DXdanxing_7beb" / "db_storage").mkdir(parents=True)
    rc = main(["--root", str(root), "accounts"])
    out = capsys.readouterr().out
    assert rc == 0
    assert "DXdanxing_7beb" in out
    assert "wxid=DXdanxing" in out


def test_accounts_command_no_data(tmp_path, capsys):
    rc = main(["--root", str(tmp_path / "nothing"), "accounts"])
    assert rc == 1
    assert "未找到" in capsys.readouterr().out
