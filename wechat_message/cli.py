# date: 2026-12-30 17:32
# author: cody
# description: 命令行入口：accounts / keys / sessions / export / serve

"""命令行入口：``python -m wechat_message <command>`` 或 ``wechat-message``。"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .account import AccountNotFoundError, list_accounts
from .client import WeChatClient, _time_range


def _cmd_accounts(args) -> int:
    accounts = list_accounts(args.root)
    if not accounts:
        print("未找到微信 4.x 账号目录")
        return 1
    for a in accounts:
        print(f"{a.name}\twxid={a.wxid}\tdir={a.account_dir}")
    return 0


def _cmd_keys(args) -> int:
    client = WeChatClient(account=args.account, root=args.root,
                          keys_file=args.keys_file, refresh_keys=args.refresh)
    keys = client.keys
    print(f"账号: {client.account.name} (wxid={client.account.wxid})")
    print(f"数据库密钥: {len(keys.db_keys)} 个")
    for rel in sorted(keys.db_keys):
        print(f"  {rel}")
    if keys.master_key:
        print("主密钥: 已缓存")
    if keys.image_aes:
        print("图片密钥: 已获取")
    else:
        print("图片密钥: 未获取（图片解密不可用）")
    print(f"密钥缓存: {client.key_store.path}")
    return 0


def _cmd_sessions(args) -> int:
    client = WeChatClient(account=args.account, root=args.root,
                          keys_file=args.keys_file)
    sessions = client.list_sessions(limit=args.limit)
    if args.json:
        rows = [s.to_dict() for s in sessions]
        for row in rows:
            row.pop("draft", None)
        print(json.dumps(rows, ensure_ascii=False, indent=2))
        return 0
    for s in sessions:
        kind = "群" if s.is_group else "单聊"
        print(f"{s.username}\t{s.display_name}\t[{kind}]\tunread={s.unread_count}\t{s.summary[:40]}")
    return 0


def _cmd_export(args) -> int:
    from .export import check_output_dir

    check_output_dir(Path(args.output))
    start, end = _time_range(args.start, args.end)
    client = WeChatClient(account=args.account, root=args.root,
                          keys_file=args.keys_file)
    formats = [f.strip() for f in args.format.split(",") if f.strip()]
    if args.media.lower() == "all":
        media = True
    elif args.media.lower() == "none":
        media = False
    else:
        media = [m.strip() for m in args.media.split(",") if m.strip()]

    usernames = args.user if args.user else None

    def progress(done, total, label):
        if total:
            pct = int(done * 100 / total)
            print(f"\r[{pct:3d}%] {done}/{total} {label[:40]:<40}", end="", flush=True)

    result = client.export(args.output, usernames=usernames, formats=formats,
                           media=media, start=start, end=end,
                           progress=progress)
    print()
    print(f"导出完成: {result.output}")
    print(f"会话: {result.sessions}  消息: {result.messages}  媒体文件: {result.media_exported}")
    print(f"格式: {', '.join(result.formats)}")
    if result.empty_sessions:
        print(f"提示: {result.empty_sessions} 个会话在指定范围内没有消息", file=sys.stderr)
    return 0


def _cmd_serve(args) -> int:
    import http.server
    import functools
    import os

    directory = str(Path(args.directory).resolve())
    if not os.path.isdir(directory):
        print(f"目录不存在: {directory}")
        return 1

    handler = functools.partial(http.server.SimpleHTTPRequestHandler,
                                directory=directory)
    server = http.server.ThreadingHTTPServer(("127.0.0.1", args.port), handler)
    print(f"预览地址: http://127.0.0.1:{args.port}/  (Ctrl+C 退出)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


def _cmd_resign_macos(args) -> int:
    from .platforms.macos import resign_wechat
    ok, err = resign_wechat()
    if ok:
        print("已对 WeChat.app 重签名（保留原有权限，添加 get-task-allow）。")
        print("请完全退出并重新打开微信，登录后再运行 keys / export。")
        return 0
    print(f"重签名失败: {err}")
    return 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="wechat-message",
        description="导出微信 4.x 本地聊天记录（文本 / 图片 / 视频 / 语音）")
    parser.add_argument("--account", help="账号目录名或 wxid（默认取最近活跃账号）")
    parser.add_argument("--root", help="微信数据根目录（如 .../xwechat_files）")
    parser.add_argument("--keys-file", help="密钥缓存文件路径（默认 ~/.wechat_message/keys.json）")

    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("accounts", help="列出本机微信账号")
    p.set_defaults(func=_cmd_accounts)

    p = sub.add_parser("keys", help="获取 / 查看账号密钥（首次需要微信在运行）")
    p.add_argument("--refresh", action="store_true", help="强制重新提取密钥")
    p.set_defaults(func=_cmd_keys)

    p = sub.add_parser("sessions", help="列出会话")
    p.add_argument("--json", action="store_true", help="以 JSON 输出")
    p.add_argument("--limit", type=int, default=None)
    p.set_defaults(func=_cmd_sessions)

    p = sub.add_parser("export", help="导出会话（原始 JSON + Markdown + Web 查看器）")
    selection = p.add_mutually_exclusive_group()
    selection.add_argument("--user", action="append", default=[],
                           help="要导出的会话 username，可重复")
    selection.add_argument("--all", action="store_true", help="导出全部会话（默认行为）")
    p.add_argument("-o", "--output", default="wechat_export", help="新目录或空目录")
    p.add_argument("--format", default="json,markdown,html",
                   help="导出格式，逗号分隔: json,markdown,html")
    p.add_argument("--media", default="all",
                   help="媒体种类: all | none | image,video,voice,file")
    p.add_argument("--start", help="起始时间（YYYY-MM-DD）")
    p.add_argument("--end", help="结束时间（YYYY-MM-DD 包含当天，也可指定时分秒）")
    p.set_defaults(func=_cmd_export)

    p = sub.add_parser("serve", help="本地启动 HTTP 服务预览导出结果")
    p.add_argument("directory", help="export 的输出目录")
    p.add_argument("--port", type=int, default=8000)
    p.set_defaults(func=_cmd_serve)

    p = sub.add_parser("resign-macos", help="macOS: 重签名微信以允许内存读取密钥")
    p.set_defaults(func=_cmd_resign_macos)

    return parser


def main(argv=None) -> int:
    # Windows 控制台/管道默认用本地编码（GBK），昵称含 emoji 时打印会抛
    # UnicodeEncodeError；改成 errors=replace，保留原编码不再崩溃。
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(errors="replace")
        except Exception:
            pass
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return args.func(args) or 0
    except (AccountNotFoundError, ValueError, OSError) as exc:
        print(f"错误: {exc}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
