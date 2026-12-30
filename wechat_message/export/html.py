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


def export_html(out_dir: Path, dataset: dict) -> None:
    assets = out_dir / "assets"
    assets.mkdir(parents=True, exist_ok=True)
    for name in ("app.js", "style.css"):
        src = VIEWER_DIR / name
        if src.exists():
            shutil.copyfile(src, assets / name)
    index_src = VIEWER_DIR / "index.html"
    if index_src.exists():
        shutil.copyfile(index_src, out_dir / "index.html")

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

    for username, payload in dataset["messages"].items():
        key = payload["key"]
        js = (
            "(window.__WM_MESSAGES = window.__WM_MESSAGES || {});\n"
            f"window.__WM_MESSAGES[{json.dumps(username, ensure_ascii=False)}] = "
            f"{json.dumps(payload, ensure_ascii=False)};\n"
        )
        (msg_dir / f"{key}.js").write_text(js, encoding="utf-8")
