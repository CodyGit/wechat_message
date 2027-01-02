# date: 2026-12-30 16:26
# author: cody
# description: 密钥管理与按账号缓存（~/.wechat_message/keys.json），首次提取后复用

"""微信数据库密钥管理。

每个账号的数据库密钥（db key）、图片密钥（AES + XOR）缓存在
``~/.wechat_message/keys.json``，同一账号只需首次提取一次，之后读取缓存
并用页 1 HMAC 校验，校验不通过或出现新的数据库分片时才重新提取。
"""

from __future__ import annotations

import hashlib
import json
import os
import sys
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

from .account import Account
from .crypto import PAGE_SIZE, derive_key, verify_key
from .dbfiles import DbFile, collect_db_files

DEFAULT_KEYS_PATH = Path.home() / ".wechat_message" / "keys.json"
KEYS_VERSION = 1
V2_MAGIC = b"\x07\x08V2\x08\x07"

_IMAGE_MAGIC_CHECKS = (
    (b"\xff\xd8\xff", "jpg"),
    (b"\x89PNG", "png"),
    (b"GIF8", "gif"),
    (b"RIFF", "webp"),
    (b"wxgf", "wxgf"),
)


@dataclass
class AccountKeys:
    """某个账号的密钥集合。"""

    db_keys: dict[str, bytes] = field(default_factory=dict)  # rel(posix) -> key bytes
    master_key: Optional[str] = None  # 主密钥 hex（可选，用于派生新分片）
    cfg_dword: Optional[int] = None  # 图片密钥派生源
    image_aes: Optional[str] = None  # 16 字节图片 AES 密钥（latin-1 字符串）
    image_xor: Optional[int] = None  # 单字节 XOR 密钥
    wxid: Optional[str] = None
    updated_at: Optional[str] = None

    def to_json(self) -> dict:
        return {
            "wxid": self.wxid,
            "db_keys": {rel: k.hex() for rel, k in sorted(self.db_keys.items())},
            "master_key": self.master_key,
            "cfg_dword": self.cfg_dword,
            "image_aes": self.image_aes,
            "image_xor": self.image_xor,
            "updated_at": self.updated_at,
        }

    @classmethod
    def from_json(cls, obj: dict) -> "AccountKeys":
        keys: dict[str, bytes] = {}
        for rel, hexkey in (obj.get("db_keys") or {}).items():
            try:
                keys[rel] = bytes.fromhex(hexkey)
            except (ValueError, TypeError):
                continue
        return cls(
            db_keys=keys,
            master_key=obj.get("master_key"),
            cfg_dword=obj.get("cfg_dword"),
            image_aes=obj.get("image_aes"),
            image_xor=obj.get("image_xor"),
            wxid=obj.get("wxid"),
            updated_at=obj.get("updated_at"),
        )


class KeyStore:
    """``~/.wechat_message/keys.json`` 读写。"""

    def __init__(self, path: Optional[str | Path] = None):
        self.path = Path(path) if path else DEFAULT_KEYS_PATH
        self._accounts: dict[str, AccountKeys] = {}
        self.load()

    def load(self) -> None:
        self._accounts = {}
        if not self.path.exists():
            return
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return
        for name, obj in (data.get("accounts") or {}).items():
            if isinstance(obj, dict):
                self._accounts[name] = AccountKeys.from_json(obj)

    def save(self) -> None:
        payload = {
            "version": KEYS_VERSION,
            "accounts": {n: k.to_json() for n, k in self._accounts.items()},
        }
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        # 在写入敏感信息之前就限制权限。在 Windows 上先关闭句柄再替换。
        tmp = tempfile.NamedTemporaryFile(mode="w", encoding="utf-8",
                                          dir=self.path.parent, delete=False)
        try:
            with tmp:
                json.dump(payload, tmp, ensure_ascii=False, indent=2)
            os.replace(tmp.name, self.path)
        finally:
            Path(tmp.name).unlink(missing_ok=True)

    def get(self, account_name: str) -> Optional[AccountKeys]:
        return self._accounts.get(account_name)

    def put(self, account_name: str, keys: AccountKeys) -> None:
        self._accounts[account_name] = keys

    def remove(self, account_name: str) -> None:
        self._accounts.pop(account_name, None)


class KeyExtractionError(RuntimeError):
    """密钥提取失败。"""


# ---------------------------------------------------------------------------
# 图片密钥工具
# ---------------------------------------------------------------------------

def derive_image_key(cfg_dword: int, wxid: str) -> tuple[str, int]:
    """由 cfgDword + wxid 派生图片密钥（微信 4.x）：aes = md5(str(dword)+wxid)[:16]。"""
    aes = hashlib.md5(f"{cfg_dword}{wxid}".encode("utf-8")).hexdigest()[:16]
    return aes, cfg_dword & 0xFF


def validate_image_key(aes_key: str, probe: bytes) -> bool:
    """用 V2 图片密文首块反测 AES 密钥是否有效。"""
    if not probe:
        return False
    try:
        key = aes_key.encode("latin-1")[:16]
        if len(key) < 16:
            return False
        dec = Cipher(algorithms.AES(key), modes.ECB()).decryptor()
        pt = dec.update(probe) + dec.finalize()
    except Exception:
        return False
    return any(pt.startswith(magic) for magic, _ in _IMAGE_MAGIC_CHECKS)


def image_probe(account: Account) -> Optional[bytes]:
    """取一张 V2 图片的密文首块（16 字节）作为密钥验证样本。"""
    base = account.msg_dir / "attach"
    if not base.is_dir():
        return None
    try:
        candidates = sorted(base.glob("*/*/Img/*.dat"))
    except OSError:
        return None
    for p in candidates:
        try:
            with open(p, "rb") as f:
                head = f.read(32)
        except OSError:
            continue
        if head[:6] == V2_MAGIC and len(head) >= 31:
            return head[15:31]
    return None


def _kvcomm_dirs(account: Account) -> list[Path]:
    """收集可能的 kvcomm 目录（Windows 与 macOS 布局）。"""
    dirs: list[Path] = []
    for env in ("APPDATA", "LOCALAPPDATA"):
        base = os.environ.get(env)
        if base:
            r = Path(base) / "Tencent" / "xwechat"
            if r.is_dir():
                dirs.extend(p for p in r.rglob("kvcomm") if p.is_dir())

    anchors = [a for a in (account.root, account.account_dir) if a]
    # 兼容旧布局：与账号目录同级的 kvcomm
    for anchor in anchors:
        if anchor.is_dir():
            dirs.extend(p for p in anchor.parent.glob("kvcomm") if p.is_dir())
    # macOS：<Documents>/app_data/net/kvcomm（wx 4.x）
    for anchor in anchors:
        for base in (anchor, anchor.parent):
            if not base or not base.is_dir():
                continue
            for rel in (("app_data", "net", "kvcomm"),
                        ("xwechat", "net", "kvcomm")):
                p = base.joinpath(*rel)
                if p.is_dir():
                    dirs.append(p)
    if sys.platform == "darwin":
        container = (Path.home() / "Library/Containers/com.tencent.xinWeChat"
                     / "Data/Documents")
        for rel in (("app_data", "net", "kvcomm"),
                    ("xwechat", "net", "kvcomm")):
            p = container.joinpath(*rel)
            if p.is_dir():
                dirs.append(p)
    return list(dict.fromkeys(dirs))


def _kvcomm_candidates(account: Account) -> list[int]:
    """从 kvcomm 的 ``key_<code>_*.statistic`` 文件名读取候选 cfgDword。"""
    dirs = _kvcomm_dirs(account)
    entries: list[tuple[float, int]] = []
    seen: set[int] = set()
    for d in dict.fromkeys(dirs):
        try:
            names = os.listdir(d)
        except OSError:
            continue
        for fn in names:
            if not (fn.startswith("key_") and fn.endswith(".statistic")):
                continue
            code_txt = fn[len("key_"):].split("_", 1)[0]
            if not code_txt.isdigit():
                continue
            code = int(code_txt)
            if code in seen:
                continue
            seen.add(code)
            try:
                mtime = os.path.getmtime(os.path.join(d, fn))
            except OSError:
                mtime = 0.0
            entries.append((mtime, code))
    entries.sort(reverse=True)
    return [code for _, code in entries]


def _find_image_key_from_kvcomm(account: Account, wxid: str,
                                probe: bytes) -> Optional[tuple[str, int]]:
    """遍历 kvcomm 候选 code 与 wxid 变体（归一化 / 原始账号目录名）反验图片密钥。"""
    wxids: list[str] = []
    for cand in (wxid, account.wxid, account.name):
        if cand and cand not in wxids:
            wxids.append(cand)
    for code in _kvcomm_candidates(account):
        for cand in wxids:
            aes, xor = derive_image_key(code, cand)
            if validate_image_key(aes, probe):
                return aes, xor
    return None


# ---------------------------------------------------------------------------
# 密钥解析
# ---------------------------------------------------------------------------

def _db_key_valid(path: Path, key: bytes) -> bool:
    try:
        with open(path, "rb") as f:
            page1 = f.read(PAGE_SIZE)
    except OSError:
        return False
    return verify_key(key, page1)


def _derive_missing(master_key: str, missing: list[DbFile],
                    out: dict[str, bytes]) -> None:
    try:
        master = bytes.fromhex(master_key)
    except ValueError:
        return
    if len(master) != 32:
        return
    for f in missing:
        try:
            with open(f.path, "rb") as fh:
                page1 = fh.read(PAGE_SIZE)
        except OSError:
            continue
        if len(page1) < PAGE_SIZE:
            continue
        derived = derive_key(master, page1[:16])
        if verify_key(derived, page1):
            out[f.rel] = derived


def _load_image_key(account: Account, keys: AccountKeys, probe: Optional[bytes],
                    get_backend) -> Optional[tuple[str, int]]:
    """解析图片密钥：缓存 → cfgDword 派生 → kvcomm 候选 → 平台内存扫描。"""
    if probe is None:
        if keys.image_aes and keys.image_xor is not None:
            return keys.image_aes, keys.image_xor
        return None
    if keys.image_aes and keys.image_xor is not None \
            and validate_image_key(keys.image_aes, probe):
        return keys.image_aes, keys.image_xor
    if keys.cfg_dword:
        aes, xor = derive_image_key(keys.cfg_dword, account.wxid)
        if validate_image_key(aes, probe):
            return aes, xor
    found = _find_image_key_from_kvcomm(account, account.wxid, probe)
    if found:
        return found
    try:
        return get_backend().scan_image_key(account, probe)
    except Exception:
        return None


def _platform_backend():
    from .platforms import get_backend
    return get_backend()


def resolve_keys(account: Account, store: Optional[KeyStore] = None,
                 refresh: bool = False) -> AccountKeys:
    """加载或提取某账号的密钥。

    先使用缓存中仍能通过页 1 HMAC 校验的密钥；缺失的库密钥先用主密钥派生，
    仍缺失（或是 ``refresh=True``）才调用平台后端扫描微信进程内存。
    """
    store = store or KeyStore()
    files = collect_db_files(account.db_dir)
    file_by_rel = {f.rel: f for f in files}
    cached = store.get(account.name)

    keys = AccountKeys(wxid=account.wxid)
    if cached and not refresh:
        keys.master_key = cached.master_key
        keys.cfg_dword = cached.cfg_dword
        keys.image_aes = cached.image_aes
        keys.image_xor = cached.image_xor
        for rel, k in cached.db_keys.items():
            f = file_by_rel.get(rel)
            if f is not None and _db_key_valid(f.path, k):
                keys.db_keys[rel] = k

    def missing_files() -> list[DbFile]:
        return [f for f in files if f.rel not in keys.db_keys]

    missing = missing_files()
    if missing and keys.master_key:
        _derive_missing(keys.master_key, missing, keys.db_keys)
        missing = missing_files()

    if missing or (refresh and not keys.db_keys):
        result = _platform_backend().extract_db_keys(account, files)
        for rel, k in result.db_keys.items():
            f = file_by_rel.get(rel)
            if f is not None and rel not in keys.db_keys and _db_key_valid(f.path, k):
                keys.db_keys[rel] = k
        if not keys.master_key and result.master_key:
            keys.master_key = result.master_key
        if keys.cfg_dword is None and result.cfg_dword is not None:
            keys.cfg_dword = result.cfg_dword
        missing = missing_files()
        if missing and keys.master_key:
            _derive_missing(keys.master_key, missing, keys.db_keys)

    # 图片密钥
    probe = image_probe(account)
    img = _load_image_key(account, keys, probe, _platform_backend)
    if img:
        keys.image_aes, keys.image_xor = img

    keys.updated_at = time.strftime("%Y-%m-%dT%H:%M:%S")
    store.put(account.name, keys)
    store.save()
    return keys
