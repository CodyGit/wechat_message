# date: 2026-12-30 16:20
# author: cody
# description: 收集 db_storage 下的数据库文件列表

"""收集 db_storage 目录下的 .db 文件（相对路径统一用 posix 分隔）。"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class DbFile:
    rel: str  # 相对 db_storage 的路径（posix 分隔，如 "contact/contact.db"）
    path: Path
    size: int


def collect_db_files(db_dir: str | Path) -> list[DbFile]:
    """遍历 db_storage 收集所有 .db 文件（排除 migrate 目录与 -wal/-shm）。"""
    db_dir = Path(db_dir)
    files: list[DbFile] = []
    for root, dirs, names in os.walk(db_dir):
        rel_root = Path(root).relative_to(db_dir).as_posix()
        if rel_root == "migrate":
            dirs[:] = []
            continue
        for name in names:
            if not name.endswith(".db") or name.endswith(("-wal", "-shm")):
                continue
            p = Path(root) / name
            rel = name if rel_root == "." else f"{rel_root}/{name}"
            try:
                files.append(DbFile(rel=rel, path=p, size=p.stat().st_size))
            except OSError:
                continue
    files.sort(key=lambda f: f.rel)
    return files
