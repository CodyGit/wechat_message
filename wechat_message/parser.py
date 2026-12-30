# date: 2026-12-30 16:45
# author: cody
# description: 消息内容解析：解压、群前缀剥离、按类型解析 XML（图片/视频/语音/文件/引用/转发等）

"""消息内容解析。

把数据库里的原始 ``message_content``（可能是 zstd 压缩的字节串）解成文本，
按 ``local_type`` 解析成归一化类型（text/image/voice/video/file/link/quote/
forward/emoji/location/card/call/system/app/other）、展示文本与结构化 data。
"""

from __future__ import annotations

import io
import re
import xml.etree.ElementTree as ET
from typing import Any, Optional

from .models import Message

_ZSTD_MAGIC = b"\x28\xb5\x2f\xfd"
_XML_MAX_LEN = 2 * 1024 * 1024
_UNSAFE_XML_RE = re.compile(r"<!\s*(?:DOCTYPE|ENTITY)", re.I)
_GROUP_PREFIX_RE = re.compile(r"^([A-Za-z0-9_\-@.]{3,64}):\n")
_MD5_RE = re.compile(rb"([0-9a-fA-F]{32})")

# 归一化类型
TEXT = "text"
IMAGE = "image"
VOICE = "voice"
VIDEO = "video"
FILE = "file"
LINK = "link"
QUOTE = "quote"
FORWARD = "forward"
EMOJI = "emoji"
LOCATION = "location"
CARD = "card"
CALL = "call"
SYSTEM = "system"
APP = "app"
OTHER = "other"


# ---------------------------------------------------------------------------
# 基础工具
# ---------------------------------------------------------------------------

def split_type(local_type: int) -> tuple[int, int]:
    """拆分微信 4.x 复合类型码：返回 (base, sub)。

    ``local_type`` 超过 32 位时，低 32 位是基础类型（49=appmsg 等），
    高 32 位是子类型（如 57<<32|49 → 引用，6<<32|49 → 文件）。
    """
    t = int(local_type or 0)
    if t > 0xFFFFFFFF:
        return t & 0xFFFFFFFF, t >> 32
    return t, 0


def _zstd_decompress(data: bytes) -> Optional[str]:
    try:
        import zstandard
    except ImportError:
        return None
    try:
        dctx = zstandard.ZstdDecompressor()
        raw = dctx.decompress(data, max_output_size=64 * 1024 * 1024)
    except Exception:
        try:
            with dctx.stream_reader(io.BytesIO(data)) as reader:
                raw = reader.read()
        except Exception:
            return None
    return raw.decode("utf-8", "replace")


def decode_content(raw: Any, ct: Any = None) -> str:
    """把原始 message_content 解成文本（zstd 压缩帧 / utf-8 / 容器头明文）。"""
    if raw is None:
        return ""
    if isinstance(raw, str):
        return raw
    data = bytes(raw)
    if data[:4] == _ZSTD_MAGIC or ct == 4:
        out = _zstd_decompress(data)
        if out is not None:
            return out
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        text = _extract_text_from_blob(data)
        return text or ""


def _looks_like_text(t: str) -> bool:
    if not t:
        return False
    printable = sum(1 for ch in t if ch in "\n\r\t" or not _is_control(ch))
    return printable / len(t) >= 0.7


def _is_control(ch: str) -> bool:
    import unicodedata
    return unicodedata.category(ch) in ("Cc", "Co", "Cs", "Cn")


def _extract_text_from_blob(content: bytes) -> Optional[str]:
    """从微信消息容器头中提取 UTF-8 明文文本（长消息压缩时兜底）。"""
    def try_off(off: int) -> Optional[str]:
        if off >= len(content):
            return None
        chunk = content[off:]
        if b"\x01\x00" in chunk:
            chunk = chunk.split(b"\x01\x00")[0]
        try:
            t = chunk.decode("utf-8")
        except UnicodeDecodeError:
            return None
        t = re.sub(r"[\x00-\x09\x0b\x0c\x0e-\x1f\x7f]+", "", t).strip()
        return t if t and _looks_like_text(t) else None

    t = try_off(10)
    if t:
        return t
    for off in range(0, min(16, len(content))):
        if off == 10:
            continue
        t = try_off(off)
        if t:
            return t
    return None


def parse_xml(text: str) -> Optional[ET.Element]:
    """安全解析 XML（拒绝 DOCTYPE/ENTITY）。"""
    if not text:
        return None
    s = text.strip()
    if len(s) > _XML_MAX_LEN or _UNSAFE_XML_RE.search(s):
        return None
    try:
        return ET.fromstring(s)
    except ET.ParseError:
        return None


def first_md5(*blobs: Any) -> Optional[str]:
    for b in blobs:
        if b is None:
            continue
        if isinstance(b, str):
            b = b.encode("utf-8", "ignore")
        m = _MD5_RE.search(b or b"")
        if m:
            return m.group(1).decode().lower()
    return None


# ---------------------------------------------------------------------------
# 各类型解析
# ---------------------------------------------------------------------------

def _xml_attr(root: Optional[ET.Element], tag: str, attr: str) -> Optional[str]:
    if root is None:
        return None
    el = root if root.tag == tag else root.find(f".//{tag}")
    if el is None:
        return None
    return el.get(attr)


def _parse_image(raw: str, packed_info: Any) -> tuple[str, dict, dict]:
    root = parse_xml(raw)
    # 本地 .dat 文件名用的是 packed_info_data 里的 32 位 md5；
    # XML 的 md5 属性可能是另一套摘要，只作兜底。
    md5 = first_md5(packed_info) or first_md5(raw)
    data: dict[str, Any] = {"md5": md5}
    img = root.find(".//img") if root is not None else None
    if img is not None:
        for k in ("length", "hdlength", "aeskey"):
            v = img.get(k)
            if v:
                data[k] = v
        if img.get("md5"):
            data["xml_md5"] = img.get("md5").lower()
            if not md5:
                md5 = data["xml_md5"]
                data["md5"] = md5
    media = {"kind": IMAGE, "md5": md5}
    return IMAGE, "[图片]", data, media


def _parse_video(raw: str, packed_info: Any) -> tuple[str, dict, dict]:
    root = parse_xml(raw)
    data: dict[str, Any] = {}
    vid = first_md5(packed_info)
    el = root.find(".//videomsg") if root is not None else None
    if el is not None:
        for k in ("md5", "newmd5", "rawmd5", "playlength", "length"):
            v = el.get(k)
            if v:
                data[k] = v
        if el.get("md5") and not vid:
            vid = el.get("md5").lower()
    data["id"] = vid
    media = {"kind": VIDEO, "id": vid}
    return VIDEO, "[视频]", data, media


def _parse_voice(raw: str, row: dict) -> tuple[str, dict, dict]:
    root = parse_xml(raw)
    data: dict[str, Any] = {}
    el = root.find(".//voicemsg") if root is not None else None
    if el is not None:
        for k, v in el.attrib.items():
            data[k] = v
    media = {"kind": VOICE, "server_id": row.get("server_id")}
    return VOICE, "[语音]", data, media


def _parse_emoji(raw: str) -> tuple[str, dict, dict]:
    root = parse_xml(raw)
    data: dict[str, Any] = {}
    el = root.find(".//emoji") if root is not None else None
    if el is not None:
        for k in ("md5", "cdnurl", "len", "width", "height"):
            v = el.get(k)
            if v:
                data[k] = v
    return EMOJI, "[动画表情]", data, {}


def _parse_location(raw: str) -> tuple[str, dict, dict]:
    root = parse_xml(raw)
    data: dict[str, Any] = {}
    el = root.find(".//location") if root is not None else None
    if el is not None:
        for k in ("x", "y", "scale", "label", "poiname"):
            v = el.get(k)
            if v:
                data[k] = v
    text = data.get("poiname") or data.get("label") or ""
    return LOCATION, f"[位置] {text}".strip(), data, {}


def _parse_appmsg(raw: str, sub: int) -> tuple[str, str, dict, Optional[dict]]:
    root = parse_xml(raw)
    appmsg = None
    if root is not None:
        appmsg = root.find(".//appmsg")
        if appmsg is None and root.tag == "appmsg":
            appmsg = root
    if appmsg is None:
        return APP, raw[:200], {}, None

    def text(tag: str) -> str:
        el = appmsg.find(tag)
        return (el.text or "").strip() if el is not None and el.text else ""

    title = text("title")
    des = text("des")
    url = text("url")
    try:
        app_type = int(text("type") or sub or 0)
    except ValueError:
        app_type = sub or 0
    data: dict[str, Any] = {"app_type": app_type, "title": title, "des": des,
                            "url": url}

    if app_type == 6:  # 文件
        attach = appmsg.find("appattach")
        size = None
        ext = ""
        if attach is not None:
            tl = (attach.findtext("totallen") or "").strip()
            if tl.isdigit():
                size = int(tl)
            ext = (attach.findtext("fileext") or "").strip()
        md5 = text("md5") or None
        data.update({"file_name": title, "size": size, "ext": ext, "md5": md5})
        media = {"kind": FILE, "name": title, "size": size, "md5": md5}
        return FILE, f"[文件] {title}", data, media

    if app_type == 5:  # 链接
        return LINK, f"[链接] {title}" if title else "[链接]", data, None

    if app_type == 57:  # 引用/回复
        ref = appmsg.find("refermsg")
        quote: dict[str, Any] = {}
        if ref is not None:
            quote = {
                "sender": (ref.findtext("fromusr") or "").strip(),
                "displayname": (ref.findtext("displayname") or "").strip(),
                "content": (ref.findtext("content") or "").strip(),
                "type": (ref.findtext("type") or "").strip(),
            }
        data["quote"] = quote
        return QUOTE, title or "[引用消息]", data, None

    if app_type == 19:  # 合并转发
        rec = appmsg.find("recordinfo")
        items: list[str] = []
        if rec is not None:
            for it in rec.findall(".//dataitem"):
                d = it.get("datadesc")
                if d:
                    items.append(d)
        data["items"] = items
        return FORWARD, f"[聊天记录] {title}" if title else "[聊天记录]", data, None

    if app_type in (33, 36):  # 小程序
        data["app_name"] = text("sourcedisplayname")
        return APP, f"[小程序] {title}" if title else "[小程序]", data, None

    if app_type == 51:  # 视频号
        return APP, f"[视频号] {title}" if title else "[视频号]", data, None

    return APP, f"[链接] {title}" if title else "[消息]", data, None


def _parse_call(raw: str) -> tuple[str, dict, dict]:
    root = parse_xml(raw)
    text = ""
    if root is not None:
        el = root.find(".//msg")
        if el is not None and el.text:
            text = el.text.strip()
        if not text and root.text:
            text = root.text.strip()
    data = {"text": text}
    return CALL, f"[通话] {text}".strip(), data, {}


def _sysmsg_text(raw: str) -> str:
    root = parse_xml(raw)
    if root is None:
        return raw
    if root.tag == "sysmsg" and root.get("type") == "revokemsg":
        content = root.findtext(".//content")
        if content:
            return content.strip()
    # 通用：拼接所有文本节点
    parts = [t.strip() for t in root.itertext() if t and t.strip()]
    return " ".join(parts).strip() or raw


def _parse_card(raw: str) -> tuple[str, dict, dict]:
    root = parse_xml(raw)
    data: dict[str, Any] = {}
    if root is not None:
        for k in ("username", "nickname"):
            v = root.get(k)
            if v:
                data[k] = v
    nick = data.get("nickname", "")
    return CARD, f"[名片] {nick}".strip(), data, {}


def _parse_body(base: int, sub: int, raw: str, packed_info: Any,
                row: dict):
    """按基础类型分派解析，返回 (type, content, data, media)。"""
    if base == 1:
        return TEXT, raw, {}, None
    if base == 3:
        return _parse_image(raw, packed_info)
    if base == 34:
        return _parse_voice(raw, row)
    if base == 43:
        return _parse_video(raw, packed_info)
    if base == 47:
        return _parse_emoji(raw)
    if base == 48:
        return _parse_location(raw)
    if base == 49:
        return _parse_appmsg(raw, sub)
    if base == 50:
        return _parse_call(raw)
    if base == 10000:
        return SYSTEM, _sysmsg_text(raw), {}, None
    if base in (11000,):
        return _parse_emoji(raw)
    if base == 66:
        return _parse_card(raw)
    return OTHER, f"[消息类型 {base}]", {}, None


# ---------------------------------------------------------------------------
# 对外的消息解析入口
# ---------------------------------------------------------------------------

def parse_message(row: dict, username: str, self_username: str) -> Message:
    """把 ``Database.messages`` 返回的一行原始消息解析成 :class:`Message`。"""
    local_type = int(row.get("local_type") or 0)
    base, sub = split_type(local_type)
    raw = decode_content(row.get("message_content"), row.get("WCDB_CT_message_content"))
    sender = row.get("sender_username") or ""

    if username.endswith("@chatroom"):
        m = _GROUP_PREFIX_RE.match(raw)
        if m:
            raw = raw[m.end():]
            if not sender:
                sender = m.group(1)

    try:
        mtype, content, data, media = _parse_body(
            base, sub, raw, row.get("packed_info_data"), row)
    except Exception:
        mtype, content, data, media = OTHER, "", {}, None

    return Message(
        local_id=int(row.get("local_id") or 0),
        server_id=int(row.get("server_id") or 0),
        shard=row.get("shard") or "",
        username=username,
        sender=sender,
        timestamp=int(row.get("create_time") or 0),
        type=mtype,
        type_code=local_type,
        content=content,
        raw=raw,
        data=data,
        media=media,
        is_self=(sender == self_username),
    )
