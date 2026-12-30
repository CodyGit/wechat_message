# date: 2026-12-30 17:10
# author: cody
# description: JSON 原始数据导出：account / contacts / sessions / messages

"""原始结构化数据导出（JSON）。"""

from __future__ import annotations

import json
from pathlib import Path


def _write_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2),
                    encoding="utf-8")


def export_json(out_dir: Path, dataset: dict) -> None:
    data_dir = out_dir / "data"
    _write_json(data_dir / "account.json", dataset["account"])
    _write_json(data_dir / "contacts.json", {
        "export_time": dataset["account"]["export_time"],
        "self": dataset["self"],
        "contacts": dataset["contacts"],
    })
    _write_json(data_dir / "sessions.json", {
        "export_time": dataset["account"]["export_time"],
        "account": dataset["account"]["wxid"],
        "sessions": dataset["sessions"],
    })
    msg_dir = data_dir / "messages"
    for username, payload in dataset["messages"].items():
        _write_json(msg_dir / f"{payload['key']}.json", payload)
