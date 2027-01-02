# date: 2026-12-30 18:02
# author: cody
# description: CLI 测试：参数解析与 accounts 子命令

from __future__ import annotations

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


def test_nonempty_destination_fails_before_client_setup(tmp_path, capsys):
    (tmp_path / "existing").write_bytes(b"keep")
    assert main(["export", "-o", str(tmp_path)]) == 2
    assert "空目录" in capsys.readouterr().err
    assert (tmp_path / "existing").read_bytes() == b"keep"


def test_sensitive_values_are_not_printed(monkeypatch, capsys):
    from types import SimpleNamespace
    from wechat_message.models import Session
    keys = SimpleNamespace(db_keys={}, master_key="mock-master", cfg_dword=987654,
                           image_aes="mock-sensitive", image_xor=245)
    client = SimpleNamespace(account=SimpleNamespace(name="demo", wxid="sample"), keys=keys,
                             key_store=SimpleNamespace(path="demo.json"),
                             list_sessions=lambda limit: [Session("demo", draft="private-draft")])
    monkeypatch.setattr("wechat_message.cli.WeChatClient", lambda **kwargs: client)
    assert main(["keys"]) == 0
    assert main(["sessions", "--json"]) == 0
    output = capsys.readouterr().out
    assert "图片密钥: 已获取" in output
    assert all(s not in output for s in ("mock-master", "987654", "mock-sensitive", "245",
                                         "private-draft", '"draft"'))


def test_invalid_dates_rejected_before_client_setup(tmp_path, capsys):
    rc = main(["export", "-o", str(tmp_path), "--start", "2026-06-02", "--end", "2026-06-01"])
    assert rc == 2
    assert "起始时间" in capsys.readouterr().err
    assert not list(tmp_path.iterdir())
