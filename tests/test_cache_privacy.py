"""仅使用空的缓存文件检查存储权限和失败清理。"""

import os
from pathlib import Path
from stat import S_IMODE

import pytest

from wechat_message.keys import KeyStore


@pytest.mark.skipif(os.name != "posix", reason="POSIX 文件权限")
def test_new_cache_is_private_before_replace(tmp_path, monkeypatch):
    path = tmp_path / "cache" / "empty.json"
    replace = os.replace

    def check_then_replace(src, dst):
        assert S_IMODE(Path(src).stat().st_mode) == 0o600
        replace(src, dst)

    monkeypatch.setattr(os, "replace", check_then_replace)
    KeyStore(path).save()
    assert S_IMODE(path.parent.stat().st_mode) == 0o700
    assert S_IMODE(path.stat().st_mode) == 0o600


def test_failed_cache_save_preserves_old_file_and_cleans_temp(tmp_path, monkeypatch):
    path = tmp_path / "empty.json"
    path.write_bytes(b"{}")

    def fail(src, dst):
        raise OSError("写入失败")

    monkeypatch.setattr(os, "replace", fail)
    with pytest.raises(OSError):
        KeyStore(path).save()
    assert path.read_bytes() == b"{}"
    assert list(tmp_path.iterdir()) == [path]
