# date: 2026-12-30 16:40
# author: cody
# description: macOS 平台密钥提取：调用随包分发的 C 扫描器（需 root），支持微信重签名辅助

"""macOS 平台密钥提取。

macOS 官方 Hardened Runtime 签名 + SIP enabled 时，即使 root 也无法
``task_for_pid`` 读取微信内存；需要 ad-hoc 签名（保留原 entitlements 并添加
``get-task-allow``）的微信进程才能 attach。``resign_wechat()`` 提供给
WeChat.app 重签名的辅助，但会修改原 App（TCC 权限可能失效），更稳妥的做法
是复制一份 WeChat.app 到临时目录只重签副本，用完删除。

密钥来源：
- 旧版内存扫描：``bin/find_all_keys_macos.<arch>`` 匹配 ``x'<key><salt>'``；
- WeChat 4.2 实测内存中已没有该字符串，需要 LLDB 在启动/登录阶段 hook
  ``CCKeyDerivationPBKDF``，捕获 32 字节主密钥 + 各库 salt，再用 PBKDF2-SHA512
  （256000 轮）派生每库页密钥。脚本见 ``bin/macos_pbkdf_hook.py``。
- 图片密钥（V2 AES + XOR）不需要 root：由 kvcomm 的
  ``key_<code>_*.statistic`` 文件名与 wxid 派生，见 ``keys.py``。
"""

from __future__ import annotations

import json
import os
import platform
import plistlib
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Optional

from ..account import Account
from ..crypto import PAGE_SIZE, verify_key
from ..dbfiles import DbFile
from .base import ExtractionResult, PlatformBackend

BIN_DIR = Path(__file__).resolve().parent.parent / "bin"


def _find_binary() -> Path:
    """按 CPU 架构找随包扫描器。"""
    machine = platform.machine()
    if machine == "arm64":
        names = ("find_all_keys_macos.arm64", "find_all_keys_macos")
    else:
        names = ("find_all_keys_macos.x86_64", "find_all_keys_macos")
    for name in names:
        p = BIN_DIR / name
        if p.is_file():
            return p
    raise RuntimeError(
        "找不到 macOS 密钥扫描器二进制（bin/find_all_keys_macos.<arch>）。"
        "x86_64 可用 bin 下的 find_all_keys_macos.c 编译："
        "cc -O2 -o find_all_keys_macos find_all_keys_macos.c -framework Foundation")


def _get_original_entitlements(app_path: str) -> Optional[dict]:
    try:
        result = subprocess.run(
            ["codesign", "-d", "--entitlements", ":-", app_path],
            capture_output=True, timeout=15)
        if result.returncode == 0 and result.stdout:
            return plistlib.loads(result.stdout)
    except Exception:
        pass
    return None


def _resign_wechat() -> tuple[bool, str]:
    """给 WeChat.app 重签名：保留原 entitlements，仅添加 get-task-allow。"""
    wechat_app = None
    for p in ("/Applications/WeChat.app",
              os.path.expanduser("~/Applications/WeChat.app")):
        if os.path.isdir(p):
            wechat_app = p
            break
    if wechat_app is None:
        return False, "未找到 WeChat.app（已搜索 /Applications 和 ~/Applications）"
    ent = _get_original_entitlements(wechat_app) or {}
    ent["com.apple.security.get-task-allow"] = True
    fd, ent_path = tempfile.mkstemp(suffix=".plist")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(plistlib.dumps(ent, fmt=plistlib.FMT_XML))
        result = subprocess.run(
            ["codesign", "--force", "--sign", "-", "--entitlements", ent_path,
             wechat_app],
            capture_output=True, text=True, timeout=60)
    finally:
        try:
            os.unlink(ent_path)
        except OSError:
            pass
    if result.returncode != 0:
        return False, f"codesign 失败: {result.stderr.strip()}"
    return True, ""


def resign_wechat() -> tuple[bool, str]:
    """公开的辅助函数：重签名微信以允许调试访问（需用户自行重启微信）。"""
    return _resign_wechat()


def _run_scanner(binary: Path, timeout: float = 180.0):
    """运行扫描器，返回 (stdout+stderr 文本, all_keys 数据 dict 或 None)。"""
    with tempfile.TemporaryDirectory() as td:
        try:
            proc = subprocess.run(
                [str(binary)], cwd=td, capture_output=True, text=True,
                timeout=timeout)
        except subprocess.TimeoutExpired:
            raise RuntimeError("密钥提取超时")
        except PermissionError:
            raise RuntimeError(
                f"无法执行 {binary}，请先 chmod +x {binary}")
        out = (proc.stdout or "") + (proc.stderr or "")
        p = Path(td) / "all_keys.json"
        data = None
        if p.exists():
            try:
                data = json.loads(p.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                data = None
        return out, data


class MacOSBackend(PlatformBackend):
    name = "macos"

    def extract_db_keys(self, account: Account,
                        db_files: list[DbFile]) -> ExtractionResult:
        binary = _find_binary()
        out, data = _run_scanner(binary)
        if data is None:
            if "task_for_pid" in out:
                raise RuntimeError(
                    "task_for_pid 失败：macOS 安全策略阻止了进程内存访问。\n"
                    "请依次执行：\n"
                    "  1. 重签名微信：python -m wechat_message resign-macos\n"
                    "  2. 完全退出并重新打开微信、登录\n"
                    "  3. 以管理员权限重新运行本程序（sudo）")
            raise RuntimeError(
                "macOS 密钥扫描器未生成 all_keys.json。\n"
                f"请确认微信已登录且以 root 运行（sudo）。扫描输出:\n{out[:2000]}")

        result = ExtractionResult(wxid=account.wxid)
        by_rel = {f.rel: f for f in db_files}
        for rel, info in data.items():
            rel_norm = rel.replace("\\", "/").lstrip("/")
            key_hex = info.get("enc_key") if isinstance(info, dict) else None
            if not key_hex:
                continue
            f = by_rel.get(rel_norm)
            if f is None:
                continue
            try:
                key = bytes.fromhex(key_hex)
            except ValueError:
                continue
            try:
                with open(f.path, "rb") as fh:
                    page1 = fh.read(PAGE_SIZE)
            except OSError:
                continue
            if verify_key(key, page1):
                result.db_keys[rel_norm] = key
        if not result.db_keys:
            raise RuntimeError(
                "macOS 密钥扫描未得到可用密钥：请确认微信 4.x 已登录，"
                "并以 root 运行（sudo python -m wechat_message keys）")
        return result

    def scan_image_key(self, account: Account,
                       probe: bytes) -> Optional[tuple[str, int]]:
        # macOS 图片密钥由 keys.py 从本地 kvcomm 文件名 + wxid 派生，
        # 不需要读取进程内存，这里无需额外扫描。
        return None
