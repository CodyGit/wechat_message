# date: 2026-12-30 16:08
# author: cody
# description: 定位微信 4.x 数据目录与账号（Windows / macOS）

"""微信 4.x 数据目录与账号发现。

目录结构（Windows / macOS 一致）::

    <数据根>/xwechat_files/<account>/db_storage/   # 加密数据库
    <数据根>/xwechat_files/<account>/msg/          # 图片、视频、文件等媒体
    <数据根>/xwechat_files/<account>/              # account 形如 "DXdanxing_7beb"

账号目录名后缀 ``_xxxx`` 是微信的哈希，去掉后即账号的 wxid（如 ``DXdanxing``）。
"""

from __future__ import annotations

import json
import os
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

_WIN_PATH_RE = re.compile(r"[A-Za-z]:[\\/][^\s\"'<>|*?\x00-\x1f]+")
_WXID_SUFFIX_RE = re.compile(r"^(.+)_([0-9a-fA-F]{4})$")
_ACCOUNT_SUBDIRS = ("xwechat_files", "WeChat Files", "xwechat_files_data")


class AccountNotFoundError(RuntimeError):
    """找不到微信数据目录或指定账号。"""


@dataclass(frozen=True)
class Account:
    name: str  # 账号目录名，如 DXdanxing_7beb
    wxid: str  # 账号唯一 id，如 DXdanxing
    root: Path  # 数据根目录（xwechat_files，内含各账号目录）
    account_dir: Path  # root / name
    db_dir: Path  # account_dir / db_storage
    msg_dir: Path  # account_dir / msg

    def __str__(self) -> str:  # pragma: no cover - 便于调试
        return f"{self.name} ({self.wxid})"


def wxid_from_name(name: str) -> str:
    """账号目录名去掉末尾 ``_xxxx`` 哈希后缀。"""
    m = _WXID_SUFFIX_RE.match(name)
    return m.group(1) if m else name


def _to_account(account_dir: Path, root: Path) -> Optional[Account]:
    db_dir = account_dir / "db_storage"
    if not db_dir.is_dir():
        return None
    return Account(
        name=account_dir.name,
        wxid=wxid_from_name(account_dir.name),
        root=root,
        account_dir=account_dir,
        db_dir=db_dir,
        msg_dir=account_dir / "msg",
    )


# ---------------------------------------------------------------------------
# 数据根目录探测
# ---------------------------------------------------------------------------

def _extract_path_from_config(text: str) -> Optional[str]:
    """从配置内容中提取数据目录路径（兼容 JSON 字段 / 纯路径 / 任意文本）。"""
    content = (text or "").strip().lstrip("﻿")
    if not content:
        return None
    try:
        obj = json.loads(content)
        if isinstance(obj, dict):
            for key in ("dataDir", "data_dir", "fileSavePath", "savePath",
                        "path", "defaultFileSavePath"):
                v = obj.get(key)
                if isinstance(v, str) and v.strip():
                    return v.strip()
        elif isinstance(obj, list):
            for item in obj:
                if isinstance(item, str) and _WIN_PATH_RE.fullmatch(item.strip()):
                    return item.strip()
    except Exception:
        pass
    m = _WIN_PATH_RE.search(content)
    return m.group(0) if m else None


def _locate_root(path: Optional[Path]) -> Optional[Path]:
    """在候选目录下定位「包含账号目录」的数据根目录。

    兼容两种布局::

        <root>/xwechat_files/<account>/db_storage
        <root>/<account>/db_storage
    """
    if path is None:
        return None
    p = Path(path)
    if not p.is_dir():
        return None
    seen: set[str] = set()
    for cand in (p,) + tuple(p / sub for sub in _ACCOUNT_SUBDIRS):
        key = os.path.normcase(str(cand))
        if key in seen or not cand.is_dir():
            continue
        seen.add(key)
        try:
            if any((d / "db_storage").is_dir() for d in cand.iterdir() if d.is_dir()):
                return cand
        except OSError:
            continue
    return None


def _windows_config_roots() -> list[Path]:
    out: list[Path] = []
    for env in ("APPDATA", "LOCALAPPDATA"):
        base = os.environ.get(env)
        if not base:
            continue
        for sub in (("Tencent", "xwechat"), ("Tencent", "xwechat", "config"),
                    ("Tencent", "WeChat")):
            d = Path(base).joinpath(*sub)
            if not d.is_dir():
                continue
            try:
                files = list(d.iterdir())
            except OSError:
                continue
            for f in files:
                if not f.is_file():
                    continue
                try:
                    raw = f.read_text(encoding="utf-8", errors="ignore")[:8192]
                except OSError:
                    continue
                path = _extract_path_from_config(raw)
                if path:
                    out.append(Path(path))
    return out


def _windows_registry_roots() -> list[Path]:
    try:
        import winreg  # type: ignore
    except ImportError:
        return []
    out: list[Path] = []
    for sub in (r"Software\Tencent\xwechat", r"Software\Tencent\xwechat\config",
                r"Software\Tencent\WeChat"):
        try:
            key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, sub)
        except OSError:
            continue
        try:
            i = 0
            while True:
                try:
                    name, data, _ = winreg.EnumValue(key, i)
                except OSError:
                    break
                i += 1
                if isinstance(data, str) and data.strip() and (
                        "path" in name.lower() or "dir" in name.lower()
                        or "save" in name.lower()):
                    out.append(Path(data.strip()))
        finally:
            winreg.CloseKey(key)
    return out


def default_data_roots() -> list[Path]:
    """当前平台可能的数据目录候选（未做存在性校验的原始候选）。"""
    roots: list[Path] = []
    home = Path.home()
    if sys.platform == "win32":
        roots.extend(_windows_config_roots())
        roots.extend(_windows_registry_roots())
        roots.append(home / "Documents")
    elif sys.platform == "darwin":
        container = (home / "Library/Containers/com.tencent.xinWeChat/Data"
                     / "Documents")
        roots.append(container)
        roots.append(container / "xwechat_files")
    else:
        roots.append(home / "Documents")
        roots.append(home / "Documents/xwechat_files")
    return roots


def find_data_root(root: Optional[str | Path] = None) -> Optional[Path]:
    """定位微信数据根目录（内含各账号目录）。``root`` 可显式指定。"""
    if root is not None:
        return _locate_root(Path(root))
    for cand in default_data_roots():
        hit = _locate_root(cand)
        if hit is not None:
            return hit
    return None


# ---------------------------------------------------------------------------
# 账号列表
# ---------------------------------------------------------------------------

def _account_mtime(account: Account) -> float:
    """账号最近活跃时间（db_storage 下 .db 文件的最大 mtime）。"""
    latest = 0.0
    try:
        for p in account.db_dir.rglob("*.db"):
            try:
                latest = max(latest, p.stat().st_mtime)
            except OSError:
                pass
    except OSError:
        pass
    return latest


def list_accounts(root: Optional[str | Path] = None) -> list[Account]:
    """列出数据根目录下的所有账号（按最近活跃时间倒序）。"""
    data_root = find_data_root(root)
    if data_root is None:
        return []
    accounts: list[Account] = []
    try:
        entries = sorted(data_root.iterdir())
    except OSError:
        return []
    for d in entries:
        if not d.is_dir():
            continue
        acc = _to_account(d, data_root)
        if acc is not None:
            accounts.append(acc)
    accounts.sort(key=_account_mtime, reverse=True)
    return accounts


def get_account(name: Optional[str] = None,
                root: Optional[str | Path] = None) -> Account:
    """获取账号；``name`` 可为账号目录名或 wxid，缺省取最近活跃的账号。"""
    accounts = list_accounts(root)
    if not accounts:
        raise AccountNotFoundError(
            "未找到微信 4.x 数据目录（xwechat_files/<account>/db_storage）。"
            "请确认微信 4.x 已登录过，或用 root 参数显式指定数据目录。")
    if name is None:
        return accounts[0]
    for a in accounts:
        if a.name == name or a.wxid == name:
            return a
    raise AccountNotFoundError(
        f"未找到账号 {name!r}，可用账号: {', '.join(a.name for a in accounts)}")
