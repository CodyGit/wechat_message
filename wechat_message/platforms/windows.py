# date: 2026-12-30 16:35
# author: cody
# description: Windows 平台密钥提取：扫描 Weixin.exe 进程内存（Config.Cipher / cfg 主密钥 / 图片 AES 密钥）

"""Windows 平台密钥提取。

微信 4.x 的数据库密钥只存在于运行中的 Weixin.exe 进程内存里：

- 每个库的密钥：扫描 ``com.Tencent.WCDB.Config.Cipher`` 配置对象（内容经 XOR 混淆，
  内含 ``x'<key><salt>'`` 十六进制字面量），用页 1 HMAC-SHA512 校验候选；
- 主密钥与 cfgDword：读 weixin.dll 的 ``global_config`` 地标 → 指针链 → cfg 对象，
  cfg+0x40 是 cfgDword（派生图片密钥），cfg+0x2B8 的密文与 DLL 内 movabs 材料 XOR 得主密钥；
- 图片 AES 密钥：cfgDword 派生失败时，在内存中扫描 16 字节候选并用真实图片密文验证。

全程只读（OpenProcess + ReadProcessMemory），不注入、不写进程内存。
"""

from __future__ import annotations

import ctypes
import re
import struct
import subprocess
import sys
import time
from typing import Optional

from ..account import Account
from ..crypto import PAGE_SIZE, derive_key, verify_key
from ..dbfiles import DbFile
from .base import ExtractionResult, PlatformBackend

CONFIG_CIPHER_NAME = b"com.Tencent.WCDB.Config.Cipher"
CONFIG_XOR_MASK = bytes.fromhex(
    "d2c7442458020000004889442450488b"
    "450048844c2448488944254048584c24"
)
HEX_LITERAL_RE = re.compile(rb"[xX]'([0-9a-fA-F]{64,192})'")

# cfg 对象提取锚点（按微信版本可能漂移，失败时走 Config.Cipher 扫描）
MASTER_DLL_PATTERN = bytes.fromhex(
    "83ec404889d64889cb0f57c00f1142100f11024c8bb1c8020000"
    "4883b9d0020000107209488b9bb8020000eb074881c3b8020000"
    "4d85f60f880a0200004983fe10736d4c89761048c746180f0000"
    "000f10030f110648b8"
)
MASTER_DLL_VERIFY = (b"488944242048b8", b"488944242848b8", b"488944243048b8")
CFG_LANDMARK = b"global_config"
CFG_PTR_BACK = 0x138
CFG_OFFSET = 0x68
CFG_DWORD_OFF = 0x40
CFG_WXID_OFF = 0x48
CFG_CIPHER_OFF = 0x2B8

_ASCII32_RE = re.compile(rb"[^a-zA-Z0-9]([a-zA-Z0-9]{32})[^a-zA-Z0-9]")
_U16_32_RE = re.compile(rb"(?:[a-zA-Z0-9]\x00){32}")

_IMAGE_MAGICS = (b"\xff\xd8\xff", b"\x89PNG", b"GIF8", b"RIFF", b"wxgf")


if sys.platform == "win32":
    from ctypes import wintypes

    class _MBI(ctypes.Structure):
        _fields_ = [
            ("BaseAddress", ctypes.c_void_p),
            ("AllocationBase", ctypes.c_void_p),
            ("AllocationProtect", wintypes.DWORD),
            ("__alignment1", wintypes.DWORD),
            ("RegionSize", ctypes.c_size_t),
            ("State", wintypes.DWORD),
            ("Protect", wintypes.DWORD),
            ("Type", wintypes.DWORD),
            ("__alignment2", wintypes.DWORD),
        ]

    class _MODULEENTRY32W(ctypes.Structure):
        _fields_ = [
            ("dwSize", wintypes.DWORD),
            ("th32ModuleID", wintypes.DWORD),
            ("th32ProcessID", wintypes.DWORD),
            ("GlblcntUsage", wintypes.DWORD),
            ("ProccntUsage", wintypes.DWORD),
            ("modBaseAddr", ctypes.c_void_p),
            ("modBaseSize", wintypes.DWORD),
            ("hModule", wintypes.HMODULE),
            ("szModule", ctypes.c_wchar * 256),
            ("szExePath", ctypes.c_wchar * 260),
        ]

    _k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _k32.OpenProcess.restype = wintypes.HANDLE
    _k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    _k32.VirtualQueryEx.argtypes = [
        wintypes.HANDLE, ctypes.c_void_p, ctypes.POINTER(_MBI), ctypes.c_size_t,
    ]
    _k32.VirtualQueryEx.restype = ctypes.c_size_t
    _k32.ReadProcessMemory.argtypes = [
        wintypes.HANDLE, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t,
        ctypes.POINTER(ctypes.c_size_t),
    ]
    _k32.CreateToolhelp32Snapshot.restype = ctypes.c_void_p
    _k32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
    _k32.CloseHandle.argtypes = [ctypes.c_void_p]
    _k32.Module32FirstW.argtypes = [ctypes.c_void_p, ctypes.POINTER(_MODULEENTRY32W)]
    _k32.Module32NextW.argtypes = [ctypes.c_void_p, ctypes.POINTER(_MODULEENTRY32W)]


def find_weixin_pids() -> list[int]:
    """用 tasklist 找 Weixin.exe 进程 PID 列表。"""
    if sys.platform != "win32":
        return []
    try:
        r = subprocess.run(
            ["tasklist", "/FI", "IMAGENAME eq Weixin.exe", "/FO", "CSV", "/NH"],
            capture_output=True, text=True, encoding="gbk", errors="replace",
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except OSError:
        return []
    pids = []
    for line in (r.stdout or "").strip().splitlines():
        parts = line.strip('"').split('","')
        if len(parts) >= 2 and parts[1].isdigit():
            pids.append(int(parts[1]))
    return pids


def _read_remote(h, addr: int, n: int) -> Optional[bytes]:
    buf = ctypes.create_string_buffer(n)
    br = ctypes.c_size_t(0)
    if _k32.ReadProcessMemory(h, ctypes.c_void_p(addr), buf, n,
                              ctypes.byref(br)) and br.value:
        return buf.raw[: br.value]
    return None


def _find_bytes(h, read, needle: bytes) -> list[int]:
    """在进程可读写内存里查找字节串，返回虚拟地址列表。"""
    hits: list[int] = []
    addr = 0
    while True:
        mbi = _MBI()
        r = _k32.VirtualQueryEx(h, ctypes.c_void_p(addr), ctypes.byref(mbi),
                                ctypes.sizeof(mbi))
        if r == 0:
            break
        if (mbi.State == 0x1000 and (mbi.Protect & 0xFF) & 0xE6
                and not (mbi.Protect & 0x100)
                and 0 < mbi.RegionSize < 0x10000000):
            buf = read(mbi.BaseAddress or 0, mbi.RegionSize)
            if buf:
                base = mbi.BaseAddress or 0
                pos = 0
                while True:
                    pos = buf.find(needle, pos)
                    if pos < 0:
                        break
                    hits.append(base + pos)
                    pos += 1
        addr = (mbi.BaseAddress or 0) + mbi.RegionSize
    return hits


def _probable_key(b: bytes) -> bool:
    return (len(b) == 32 and len(set(b)) >= 15
            and b not in {b"\x00" * 32, b"\xff" * 32})


def _read_page1(path) -> bytes:
    try:
        with open(path, "rb") as f:
            return f.read(PAGE_SIZE)
    except OSError:
        return b""


def _extract_keys_pid(pid: int, db_files: list[DbFile],
                      tested: set[bytes]) -> dict[str, bytes]:
    """扫描 Config.Cipher 对象，返回 {rel: key}。"""
    h = _k32.OpenProcess(0x0010 | 0x0400, False, pid)
    if not h:
        return {}
    keys: dict[str, bytes] = {}
    page1_cache: dict[str, bytes] = {}
    try:
        def read(addr: int, n: int):
            return _read_remote(h, addr, n)

        needles = _find_bytes(h, read, CONFIG_CIPHER_NAME)
        if not needles:
            return {}
        pairs = [struct.pack("<Q", addr) + struct.pack("<Q", len(CONFIG_CIPHER_NAME))
                 for addr in needles]
        for pair in pairs:
            for qaddr in _find_bytes(h, read, pair):
                node = read(qaddr - 0x10, 0x50)
                if not node or len(node) < 0x40:
                    continue
                if struct.unpack_from("<Q", node, 0x10)[0] not in needles:
                    continue
                if struct.unpack_from("<Q", node, 0x18)[0] != len(CONFIG_CIPHER_NAME):
                    continue
                config_ptr = struct.unpack_from("<Q", node, 0x28)[0]
                if not (0x10000 <= config_ptr < 0x800000000000):
                    continue
                obj = read(config_ptr + 0x88, 0x28)
                if not obj or len(obj) < 0x18:
                    continue
                data_ptr = struct.unpack_from("<Q", obj, 0x8)[0]
                data_len = struct.unpack_from("<Q", obj, 0x10)[0]
                if not (0 < data_len <= 1024
                        and 0x10000 <= data_ptr < 0x800000000000):
                    continue
                blob = read(data_ptr, int(data_len))
                if not blob or len(blob) != data_len:
                    continue
                decoded = bytes(v ^ CONFIG_XOR_MASK[i % len(CONFIG_XOR_MASK)]
                                for i, v in enumerate(blob))
                for m in HEX_LITERAL_RE.finditer(decoded):
                    run = m.group(1).decode().lower()
                    starts = [0]
                    if len(run) > 96:
                        starts += list(range(0, len(run) - 63, 32))
                        starts.append(len(run) - 64)
                    for s in dict.fromkeys(starts):
                        if s + 64 > len(run):
                            continue
                        cand = bytes.fromhex(run[s:s + 64])
                        if cand in tested or not _probable_key(cand):
                            continue
                        tested.add(cand)
                        explicit = (bytes.fromhex(run[s + 64: s + 96])
                                    if s + 96 <= len(run) else None)
                        salt_choices: list[Optional[bytes]] = [None]
                        if explicit:
                            salt_choices.append(explicit)
                        for salt_opt in salt_choices:
                            for f in db_files:
                                if f.rel in keys:
                                    continue
                                page1 = page1_cache.get(f.rel)
                                if page1 is None:
                                    page1 = page1_cache[f.rel] = _read_page1(f.path)
                                if verify_key(cand, page1, salt=salt_opt):
                                    keys[f.rel] = cand + (salt_opt or b"")
                                    break
    finally:
        _k32.CloseHandle(h)
    return keys


def _derive_keys_from_master(master_hex: str,
                             db_files: list[DbFile]) -> dict[str, bytes]:
    try:
        master = bytes.fromhex(master_hex)
    except ValueError:
        return {}
    if len(master) != 32:
        return {}
    keys: dict[str, bytes] = {}
    for f in db_files:
        page1 = _read_page1(f.path)
        if len(page1) < PAGE_SIZE:
            continue
        derived = derive_key(master, page1[:16])
        if verify_key(derived, page1):
            keys[f.rel] = derived
    return keys


# ---------------------------------------------------------------------------
# cfg 对象（主密钥 / cfgDword / wxid）
# ---------------------------------------------------------------------------

def _find_weixin_module(pid: int) -> Optional[tuple[int, int, str]]:
    if sys.platform != "win32":
        return None
    snap = _k32.CreateToolhelp32Snapshot(0x08 | 0x10, pid)
    if not snap or snap == -1 or snap == (1 << 64) - 1:
        return None
    try:
        me = _MODULEENTRY32W()
        me.dwSize = ctypes.sizeof(me)
        ok = _k32.Module32FirstW(snap, ctypes.byref(me))
        while ok:
            if me.szModule and me.szModule.lower() == "weixin.dll":
                return (me.modBaseAddr or 0), me.modBaseSize, me.szExePath
            me.dwSize = ctypes.sizeof(me)
            ok = _k32.Module32NextW(snap, ctypes.byref(me))
    finally:
        _k32.CloseHandle(snap)
    return None


def _extract_movabs_xor_key(dll_path: str) -> Optional[bytes]:
    """从 weixin.dll 特征码后的 4×movabs 立即数取出 32 字节 XOR 材料。"""
    try:
        with open(dll_path, "rb") as f:
            data = f.read()
    except OSError:
        return None
    hit = data.find(MASTER_DLL_PATTERN)
    if hit < 0:
        return None
    take = min(200, len(data) - hit)
    hex_txt = data[hit:hit + take].hex()
    hex_txt = hex_txt[len(MASTER_DLL_PATTERN) * 2:]
    key = ""
    for vf in MASTER_DLL_VERIFY:
        if len(hex_txt) < 30 or hex_txt[16:30] != vf.decode():
            return None
        key += hex_txt[0:16]
        hex_txt = hex_txt[30:]
    if len(hex_txt) < 16:
        return None
    key += hex_txt[0:16]
    try:
        return bytes.fromhex(key)
    except ValueError:
        return None


def _read_remote_string(h, read, addr: int) -> str:
    """跨进程读 MSVC x64 std::string（SSO: size<=15 内联，否则堆指针）。"""
    sz_buf = read(addr + 16, 8)
    if not sz_buf:
        return ""
    size = struct.unpack_from("<Q", sz_buf)[0]
    if size <= 0 or size > 0x7FFFFFFF:
        return ""
    if size <= 15:
        data = read(addr, size)
    else:
        p_buf = read(addr, 8)
        if not p_buf:
            return ""
        data = read(struct.unpack_from("<Q", p_buf)[0], size)
    if not data:
        return ""
    return data[:size].decode("utf-8", "replace")


def _read_remote_bytes(h, read, addr: int) -> Optional[bytes]:
    """跨进程读字节缓冲（std::string 布局：data@+0, size@+16, cap@+24）。"""
    sz_buf = read(addr + 16, 8)
    if not sz_buf:
        return None
    size = struct.unpack_from("<Q", sz_buf)[0]
    if size <= 0 or size > 0x400:
        return None
    cap_buf = read(addr + 24, 4)
    cap = struct.unpack_from("<I", cap_buf)[0] if cap_buf else 0
    if (cap | 0xF) == 0xF:
        data = read(addr, size)
    else:
        p_buf = read(addr, 8)
        if not p_buf:
            return None
        data = read(struct.unpack_from("<Q", p_buf)[0], size)
    if not data or len(data) != size:
        return None
    return data[:size]


def extract_master_key_from_cfg(pid: int) -> Optional[tuple[str, int, str]]:
    """从 Weixin.exe 进程提取 (主密钥 hex, cfgDword, wxId)。失败返回 None。"""
    base, mod_size, dll_path = _find_weixin_module(pid) or (0, 0, "")
    if not base or not dll_path or mod_size <= 0 or mod_size >= 0x40000000:
        return None
    h = _k32.OpenProcess(0x0010 | 0x0400, False, pid)
    if not h:
        return None
    try:
        def read(addr: int, n: int):
            return _read_remote(h, addr, n)

        image = read(base, mod_size)
        if not image or len(image) != mod_size:
            return None
        pos = -1
        for i in range(len(image) - 8, 0, -8):
            if struct.unpack_from("<I", image, i)[0] == len(CFG_LANDMARK):
                cap = struct.unpack_from("<I", image, i + 8)[0]
                if cap and (cap | 0xF) == 0xF and i - 16 >= 0:
                    if image[i - 16:i - 16 + len(CFG_LANDMARK)] == CFG_LANDMARK:
                        pos = i
                        break
        if pos < 0:
            return None
        v18_buf = read(base + pos - CFG_PTR_BACK, 8)
        if not v18_buf:
            return None
        v18 = struct.unpack_from("<Q", v18_buf)[0]
        cfg_buf = read(v18 + CFG_OFFSET, 8)
        if not cfg_buf:
            return None
        cfg = struct.unpack_from("<Q", cfg_buf)[0]
        if not (0x10000 <= cfg < 0x800000000000):
            return None
        dw_buf = read(cfg + CFG_DWORD_OFF, 4)
        cfg_dword = struct.unpack_from("<I", dw_buf)[0] if dw_buf else 0
        wxid = _read_remote_string(h, read, cfg + CFG_WXID_OFF)
        cipher = _read_remote_bytes(h, read, cfg + CFG_CIPHER_OFF)
        if not cipher:
            return None
        material = _extract_movabs_xor_key(dll_path)
        if not material or len(material) != len(cipher):
            return None
        master = bytes(a ^ b for a, b in zip(cipher, material))
        return master.hex(), cfg_dword, wxid
    finally:
        _k32.CloseHandle(h)


# ---------------------------------------------------------------------------
# 图片 AES 密钥内存扫描（兜底）
# ---------------------------------------------------------------------------

def _try_image_key(key16: bytes, probe: bytes) -> bool:
    try:
        from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
        dec = Cipher(algorithms.AES(key16), modes.ECB()).decryptor()
        pt = dec.update(probe) + dec.finalize()
    except Exception:
        return False
    return any(pt.startswith(m) for m in _IMAGE_MAGICS)


def scan_image_key_from_memory(probe: bytes,
                               timeout: float = 60.0) -> Optional[tuple[str, int]]:
    """在 Weixin.exe 内存里找 16 字节图片 AES 密钥（ASCII32 / UTF-16 / 原始字节）。"""
    if sys.platform != "win32" or not probe:
        return None
    pids = find_weixin_pids()
    if not pids:
        return None
    deadline = time.monotonic() + timeout
    for pid in pids:
        if time.monotonic() >= deadline:
            return None
        h = _k32.OpenProcess(0x0010 | 0x0400, False, pid)
        if not h:
            continue
        try:
            addr = 0
            while time.monotonic() < deadline:
                mbi = _MBI()
                if not _k32.VirtualQueryEx(h, ctypes.c_void_p(addr),
                                           ctypes.byref(mbi), ctypes.sizeof(mbi)):
                    break
                if (mbi.State == 0x1000 and (mbi.Protect & 0xFF) & 0xE6
                        and not (mbi.Protect & 0x100)
                        and 0 < mbi.RegionSize < 0x2000000):
                    buf = _read_remote(h, mbi.BaseAddress or 0, mbi.RegionSize)
                    if buf:
                        for m in _ASCII32_RE.finditer(buf):
                            key = m.group(1)[:16]
                            if _try_image_key(key, probe):
                                return key.decode("ascii"), 0
                        for m in _U16_32_RE.finditer(buf):
                            key = bytes(b for i, b in enumerate(m.group()) if i % 2 == 0)[:16]
                            if _try_image_key(key, probe):
                                return key.decode("ascii"), 0
                        for i in range(len(buf) - 15):
                            if time.monotonic() >= deadline:
                                return None
                            key = buf[i:i + 16]
                            if _try_image_key(key, probe):
                                return key.decode("latin-1"), 0
                addr = (mbi.BaseAddress or 0) + mbi.RegionSize
        finally:
            _k32.CloseHandle(h)
    return None


class WindowsBackend(PlatformBackend):
    name = "windows"

    def extract_db_keys(self, account: Account,
                        db_files: list[DbFile]) -> ExtractionResult:
        pids = find_weixin_pids()
        if not pids:
            raise RuntimeError(
                "未检测到 Weixin.exe，请先登录微信 4.x 桌面端再提取密钥")
        result = ExtractionResult(wxid=account.wxid)

        tested: set[bytes] = set()
        for pid in pids:
            try:
                keys = _extract_keys_pid(pid, db_files, tested)
            except Exception:
                keys = {}
            result.db_keys.update(keys)
            if len(result.db_keys) >= len(db_files):
                break

        for pid in pids:
            try:
                got = extract_master_key_from_cfg(pid)
            except Exception:
                got = None
            if got:
                master_hex, cfg_dword, wxid = got
                result.master_key = master_hex
                result.cfg_dword = cfg_dword
                if wxid:
                    result.wxid = wxid
                break

        if result.master_key:
            for rel, k in _derive_keys_from_master(result.master_key, db_files).items():
                result.db_keys.setdefault(rel, k)

        if not result.db_keys:
            raise RuntimeError(
                "未能从微信进程提取到数据库密钥：请确认微信已登录，"
                "且运行本程序的权限不低于微信（微信以管理员运行时需同样以管理员运行）")
        return result

    def scan_image_key(self, account: Account,
                       probe: bytes) -> Optional[tuple[str, int]]:
        return scan_image_key_from_memory(probe)
