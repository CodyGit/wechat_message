# date: 2026-12-30 17:16
# author: cody
# description: HTML 导出：写出 Viewer 静态资源与可离线加载的 JS 数据

"""HTML 导出：复制查看器静态资源，并把数据集写成 ``window`` 变量供 file:// 离线加载。"""

from __future__ import annotations

import json
import shutil
from pathlib import Path

VIEWER_DIR = Path(__file__).resolve().parent.parent / "viewer"


def _js_assign(var: str, payload) -> str:
    return f"window.{var} = {json.dumps(payload, ensure_ascii=False)};\n"


def write_index(out_dir: Path, dataset: dict) -> None:
    assets = out_dir / "assets"
    assets.mkdir(parents=True, exist_ok=True)
    for name in ("app.js", "style.css"):
        shutil.copyfile(VIEWER_DIR / name, assets / name)
    shutil.copyfile(VIEWER_DIR / "index.html", out_dir / "index.html")

    data_dir = out_dir / "data"
    msg_dir = data_dir / "messages"
    msg_dir.mkdir(parents=True, exist_ok=True)

    index_payload = {
        "account": dataset["account"],
        "self": dataset["self"],
        "contacts": dataset["contacts"],
        "sessions": dataset["sessions"],
    }
    (data_dir / "index.js").write_text(
        _js_assign("__WM_INDEX__", index_payload), encoding="utf-8")


def write_messages(out_dir: Path, payload: dict) -> None:
    msg_dir = out_dir / "data" / "messages"
    msg_dir.mkdir(parents=True, exist_ok=True)
    with (msg_dir / f"{payload['key']}.js").open("w", encoding="utf-8") as f:
        f.write("(window.__WM_MESSAGES = window.__WM_MESSAGES || {});\n")
        username = json.dumps(payload["username"], ensure_ascii=False)
        f.write(f"window.__WM_MESSAGES[{username}] = ")
        json.dump(payload, f, ensure_ascii=False)
        f.write(";\n")


def export_html(out_dir: Path, dataset: dict) -> None:
    """兼容直接传入完整数据集的调用方。"""
    write_index(out_dir, dataset)
    for username, payload in dataset["messages"].items():
        write_messages(out_dir, {**payload, "username": username})
