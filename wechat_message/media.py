# date: 2026-12-30 16:52
# author: cody
# description: 媒体导出：图片 .dat 解密（v1/v2）、视频、语音 SILK→mp3、文件

"""媒体导出：把消息引用的图片 / 视频 / 语音 / 文件从微信本地缓存导出到输出目录。

- 图片：``msg/attach/<md5(chat)>/<YYYY-MM>/Img/<md5>.dat``（三档：``_h`` 原图 /
  ``.dat`` 微信下发版本 / ``_t`` 缩略图），按 V1（XOR）/ V2（AES-ECB + XOR）解密；
- 视频：``msg/video/<YYYY-MM>/<id>.mp4``（id 来自 packed_info_data）；
- 语音：``media_*.db`` 的 ``VoiceInfo.voice_data``（SILK），silkdec → PCM → mp3；
- 文件：``msg/file/<YYYY-MM>/<原文件名>``。
"""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Optional

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

from .account import Account
from .db import Database
from .keys import AccountKeys
from .models import Message

V1_MAGIC = b"\x07\x08\x05\x56\x02\x05"
V2_MAGIC = b"\x07\x08V2\x08\x07"
_FOOTER_MAX = 32
_PKG_BIN_DIR = Path(__file__).resolve().parent / "bin"


def safe_name(name: str) -> str:
    """把 username 转成安全的文件名/目录名。"""
    out = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "_", name).strip(" .")
    return out or hashlib.md5(name.encode("utf-8")).hexdigest()[:16]


def _aligned_aes_block_size(aes_size: int) -> int:
    return aes_size + (16 - aes_size % 16) if aes_size % 16 else aes_size + 16


def _key16_bytes(key: str) -> bytes:
    data = key.encode("latin-1")
    return data[:16] if len(data) >= 16 else data.ljust(16, b"\x00")


def _strip_footer(plain: bytes) -> bytes:
    """按图片结束标记裁掉 V2 容器尾部可能追加的页脚。"""
    marks = ((b"\xff\xd8", b"\xff\xd9"),
             (b"\x89PNG\r\n\x1a\n", b"\x49\x45\x4e\x44\xae\x42\x60\x82"))
    for soi, end in marks:
        if not plain.startswith(soi) or len(plain) <= len(end):
            continue
        if plain.endswith(end):
            return plain
        i = plain.rfind(end)
        if i > 0 and len(plain) - i - len(end) <= _FOOTER_MAX:
            return plain[:i + len(end)]
    return plain


def image_ext(data: bytes) -> str:
    if data[:3] == b"\xff\xd8\xff":
        return "jpg"
    if data[:4] == b"\x89PNG":
        return "png"
    if data[:3] == b"GIF":
        return "gif"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    if data[:4] == b"wxgf":
        return "wxgf"
    return "img"


def decrypt_image_bytes(data: bytes, aes_key: Optional[str],
                        xor_key: Optional[int]) -> bytes:
    """解密 .dat 图片字节，自动识别 V1 / V2 / 早期纯 XOR 格式。"""
    if not data:
        raise ValueError("空图片文件")
    magic = data[:6]
    if magic == V2_MAGIC:
        return _decrypt_v2(data, aes_key, xor_key)
    if magic == V1_MAGIC:
        key = xor_key if xor_key is not None else (data[6] or 0x88)
        body = data[22:]
        return bytes(b ^ (key & 0xFF) for b in body)
    for cand in (0x88, 0x30, 0xFF, 0xE9):
        out = bytes(b ^ cand for b in data)
        if out[:3] == b"\xff\xd8\xff" or out[:4] == b"\x89PNG":
            return out
    raise ValueError("无法识别的图片加密格式")


def _decrypt_v2(data: bytes, aes_key: Optional[str], xor_key: Optional[int]) -> bytes:
    if len(data) < 31:
        raise ValueError("V2 图片密文首块不完整")
    if not aes_key:
        raise ImageKeyUnavailable("缺少图片 AES 密钥，请先执行密钥提取")
    aes_size, xor_size = struct.unpack_from("<LL", data, 6)
    blk = _aligned_aes_block_size(aes_size)
    off = 15
    aes_data = data[off: off + blk]
    off += blk
    raw_data = data[off: len(data) - xor_size]
    xor_data = data[len(data) - xor_size:]
    dec = Cipher(algorithms.AES(_key16_bytes(aes_key)), modes.ECB()).decryptor()
    pt = dec.update(aes_data) + dec.finalize()
    pad = pt[-1] if pt else 0
    if 1 <= pad <= 16 and all(b == pad for b in pt[-pad:]):
        pt = pt[:-pad]
    xk = xor_key if xor_key is not None else 0x88
    out = pt + raw_data + bytes(b ^ (xk & 0xFF) for b in xor_data)
    return _strip_footer(out)


class ImageKeyUnavailable(RuntimeError):
    """图片 AES 密钥不可用。"""


# ---------------------------------------------------------------------------
# 语音：SILK → PCM → mp3
# ---------------------------------------------------------------------------

def _find_silkdec() -> Optional[Path]:
    env = os.environ.get("WECHAT_MESSAGE_SILKDEC")
    if env and Path(env).is_file():
        return Path(env)
    names = ("silkdec.exe", "silkdec") if sys.platform == "win32" else ("silkdec",)
    for name in names:
        p = _PKG_BIN_DIR / name
        if p.is_file():
            return p
    exe = shutil.which("silkdec") or shutil.which("silkdec.exe")
    return Path(exe) if exe else None


def silk_to_pcm(silk: bytes, rate: int = 24000) -> Optional[bytes]:
    """用 silkdec 解码 SILK 为 16bit PCM。找不到解码器返回 None。"""
    exe = _find_silkdec()
    if exe is None:
        return None
    with tempfile.TemporaryDirectory() as td:
        silk_path = os.path.join(td, "in.silk")
        pcm_path = os.path.join(td, "out.pcm")
        with open(silk_path, "wb") as f:
            f.write(silk)
        try:
            proc = subprocess.run([str(exe), silk_path, pcm_path, str(rate)],
                                  capture_output=True, timeout=60)
        except Exception:
            return None
        if proc.returncode != 0 or not os.path.exists(pcm_path):
            return None
        with open(pcm_path, "rb") as f:
            data = f.read()
        return data or None


def pcm_to_mp3(pcm: bytes, rate: int = 24000, bitrate: int = 48) -> Optional[bytes]:
    """PCM（单声道 16bit）编码为 mp3；lameenc 不可用时返回 None。"""
    try:
        import lameenc
    except ImportError:
        return None
    enc = lameenc.Encoder()
    enc.set_bit_rate(bitrate)
    enc.set_in_sample_rate(rate)
    enc.set_out_sample_rate(rate)
    enc.set_channels(1)
    enc.set_quality(2)
    out = enc.encode(pcm)
    out += enc.flush()
    return out or None


def silk_to_mp3(silk: bytes) -> Optional[bytes]:
    pcm = silk_to_pcm(silk)
    if not pcm:
        return None
    return pcm_to_mp3(pcm)


# ---------------------------------------------------------------------------
# 媒体导出器
# ---------------------------------------------------------------------------

class MediaExporter:
    """按消息把图片 / 视频 / 语音 / 文件导出到输出目录（media/ 下）。"""

    def __init__(self, account: Account, db: Database, keys: AccountKeys,
                 out_dir: str | Path, *,
                 image: bool = True, video: bool = True,
                 voice: bool = True, file: bool = True,
                 ffmpeg: Optional[str] = None):
        self.account = account
        self.db = db
        self.keys = keys
        self.out_dir = Path(out_dir)
        self.enable = {"image": image, "video": video, "voice": voice,
                       "file": file}
        self._ffmpeg = ffmpeg
        self._xor_guess: Optional[int] = None

    # ---------------- images ----------------
    def _image_files(self, chat: str, md5: str) -> dict[str, Path]:
        base = self.account.msg_dir / "attach" / hashlib.md5(chat.encode()).hexdigest()
        want = {md5 + "_h.dat": "original", md5 + ".dat": "mid",
                md5 + "_t.dat": "thumb"}
        out: dict[str, Path] = {}
        try:
            for p in base.glob(f"*/Img/{md5}*.dat"):
                tier = want.get(p.name)
                if tier and tier not in out:
                    out[tier] = p
        except OSError:
            pass
        return out

    def _guess_xor(self, files: dict[str, Path]) -> int:
        if self.keys.image_xor is not None:
            return self.keys.image_xor
        if self._xor_guess is not None:
            return self._xor_guess
        key = 0x88
        for p in files.values():
            try:
                size = p.stat().st_size
                with open(p, "rb") as f:
                    f.seek(max(0, size - 2 - _FOOTER_MAX))
                    tail = f.read()
            except OSError:
                continue
            for off in range(len(tail) - 1):
                cand = tail[-2 - off] ^ 0xFF
                if tail[-1 - off] ^ cand == 0xD9:
                    key = cand
                    break
            else:
                continue
            break
        self._xor_guess = key
        return key

    def _wxgf_to_jpg(self, data: bytes) -> Optional[bytes]:
        exe = self._ffmpeg or shutil.which("ffmpeg")
        if not exe:
            return None
        start = data.find(b"\x00\x00\x00\x01")
        if start < 0:
            return None
        with tempfile.TemporaryDirectory() as td:
            src = os.path.join(td, "in.hevc")
            dst = os.path.join(td, "out.jpg")
            with open(src, "wb") as f:
                f.write(data[start:])
            try:
                r = subprocess.run(
                    [exe, "-y", "-v", "error", "-i", src, "-frames:v", "1", dst],
                    capture_output=True, timeout=30)
            except Exception:
                return None
            if r.returncode != 0 or not os.path.exists(dst):
                return None
            with open(dst, "rb") as f:
                out = f.read()
            return out if out[:3] == b"\xff\xd8\xff" else None

    def export_image(self, chat: str, md5: Optional[str]) -> Optional[str]:
        if not md5 or not self.enable["image"]:
            return None
        files = self._image_files(chat, md5)
        if not files:
            return None
        aes = self.keys.image_aes
        xor = self._guess_xor(files)
        for tier in ("original", "mid", "thumb"):
            p = files.get(tier)
            if p is None:
                continue
            try:
                data = decrypt_image_bytes(p.read_bytes(), aes, xor)
            except Exception:
                continue
            ext = image_ext(data)
            if ext == "wxgf":
                jpg = self._wxgf_to_jpg(data)
                if jpg:
                    data, ext = jpg, "jpg"
            rel = f"media/images/{safe_name(chat)}/{md5}.{ext}"
            out = self.out_dir / rel
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_bytes(data)
            return rel
        return None

    # ---------------- videos ----------------
    def export_video(self, chat: str, video_id: Optional[str]) -> Optional[str]:
        if not video_id or not self.enable["video"]:
            return None
        base = self.account.msg_dir / "video"
        if not base.is_dir():
            return None
        candidates: list[Path] = []
        try:
            candidates += list(base.glob(f"*/{video_id}.mp4"))
            candidates += list(base.glob(f"*/{video_id}_raw.mp4"))
        except OSError:
            pass
        if not candidates:
            return None
        src = candidates[0]
        rel = f"media/videos/{safe_name(chat)}/{video_id}.mp4"
        out = self.out_dir / rel
        out.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, out)
        return rel

    # ---------------- voices ----------------
    def export_voice(self, chat: str, server_id: int,
                     local_id: int) -> Optional[str]:
        if not self.enable["voice"]:
            return None
        blob = self.db.voice_blob(chat, server_id)
        if not blob:
            return None
        mp3 = silk_to_mp3(blob)
        if mp3:
            rel = f"media/voices/{safe_name(chat)}/{local_id}.mp3"
            out = self.out_dir / rel
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_bytes(mp3)
            return rel
        rel = f"media/voices/{safe_name(chat)}/{local_id}.silk"
        out = self.out_dir / rel
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(blob)
        return rel

    # ---------------- files ----------------
    def export_file(self, chat: str, name: Optional[str], md5: Optional[str],
                    size: Optional[int], timestamp: int) -> Optional[str]:
        if not name or not self.enable["file"]:
            return None
        base = self.account.msg_dir / "file"
        name = os.path.basename(name.replace("\\", "/"))
        candidates: list[Path] = []
        month = time.strftime("%Y-%m", time.localtime(timestamp)) if timestamp else ""
        try:
            if month:
                p = base / month / name
                if p.is_file():
                    candidates.append(p)
            if not candidates:
                candidates += list(base.glob(f"*/{name}"))
        except OSError:
            pass
        src = None
        for p in candidates:
            if size is not None and p.stat().st_size != size:
                continue
            if md5 and self._file_md5(p) != md5.lower():
                continue
            src = p
            break
        if src is None:
            return None
        rel = f"media/files/{safe_name(chat)}/{name}"
        out = self.out_dir / rel
        out.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, out)
        return rel

    @staticmethod
    def _file_md5(path: Path) -> str:
        h = hashlib.md5()
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(1024 * 1024), b""):
                h.update(chunk)
        return h.hexdigest()

    # ---------------- dispatch ----------------
    def export_message(self, message: Message) -> Optional[str]:
        """按消息类型导出对应媒体，并把相对路径写进 ``message.media['path']``。"""
        if not message.media:
            return None
        kind = message.media.get("kind")
        rel = None
        try:
            if kind == "image":
                rel = self.export_image(message.username, message.media.get("md5"))
            elif kind == "video":
                rel = self.export_video(message.username, message.media.get("id"))
            elif kind == "voice":
                rel = self.export_voice(message.username,
                                        message.media.get("server_id") or 0,
                                        message.local_id)
            elif kind == "file":
                rel = self.export_file(message.username, message.media.get("name"),
                                       message.media.get("md5"),
                                       message.media.get("size"), message.timestamp)
        except Exception:
            rel = None
        if rel:
            message.media["path"] = rel
        return rel
