# wechat_message

导出微信 4.x 本地聊天记录（文本 / 图片 / 视频 / 语音）的 Python 库，支持 Windows 与 macOS。

- 直接读取本机微信 4.x 数据库（SQLCipher 4）与媒体缓存，不依赖网络与微信 UI 自动化
- 同一账号只需首次提取一次密钥（缓存在 `~/.wechat_message/keys.json`，之后离线可用）
- 所有会话与消息都以唯一 id（username / wxid）关联，备注改名不影响对应关系
- 支持导出：原始 JSON 数据、Markdown、以及仿 Web 版微信的离线 HTML 查看器
- 命令行入口：`wechat-message` / `python -m wechat_message`

## 安装

```bash
pip install -e .
```

依赖：`cryptography`、`zstandard`、`lameenc`（语音转 mp3）。Python >= 3.10。

## 使用

### 命令行

```bash
# 列出本机微信账号
wechat-message accounts

# 获取/查看当前账号的密钥（首次需要微信已登录并在运行）
wechat-message keys

# 列出会话
wechat-message sessions

# 导出全部会话：原始 JSON + Markdown + HTML 查看器 + 媒体
wechat-message export -o export_out

# 只导出指定会话（username 可用 sessions 命令查看）
wechat-message export --user wsshuai2111 --user 53795862343@chatroom -o export_out

# 指定格式 / 媒体类型 / 时间范围
wechat-message export -o export_out --format html,json --media image,video,voice,file \
    --start 2026-01-01 --end 2026-12-31

# 本地起 HTTP 服务预览（也可以直接双击 index.html）
wechat-message serve export_out --port 8000

# macOS：重签名微信以允许读取进程内存（仅在 task_for_pid 失败时需要）
wechat-message resign-macos
```

### Python API

```python
from wechat_message import WeChatClient

client = WeChatClient()                     # 自动定位最近活跃账号，加载缓存密钥
sessions = client.list_sessions()           # [Session(username, display_name, ...)]
contacts = client.contacts()                # {wxid: Contact(nickname, remark, ...)}

msgs = client.get_messages("filehelper")    # [Message(...)]，时间正序
for m in msgs[:5]:
    print(m.id, m.type, m.sender, m.content)

# 导出（json + markdown + html + 媒体）
result = client.export("export_out")
print(result.sessions, result.messages, result.media_exported)
```

指定账号或数据目录：

```python
client = WeChatClient(account="DXdanxing_7beb")        # 账号目录名或 wxid
client = WeChatClient(root=r"D:\wechat\xwechat_files")  # 显式指定数据根目录
```

## 导出范围与隐私

- 每次选择新目录或空目录。已有内容时程序会停止并保留原文件，避免把多次导出的数据混在一起。
- 起止时间包含边界。只填写结束日期时会包含本地时间的整个结束日，填写时分秒时精确到指定时刻。
- 指定的会话不在列表中且范围内查不到消息时，导出会报错。已知会话没有匹配消息时会计入
  `ExportResult.empty_sessions`。按时间筛选全部会话时，索引省略没有匹配消息的会话。
- 联系人索引只保留相关会话和发言者的标识与显示名。显示名可能包含个人备注。
  会话摘要取自本次导出的消息，不导出草稿、未读数和本机账号目录。
- 消息按会话写出，查看器每页最多显示 200 条。搜索覆盖整个当前会话。
  单个会话仍需完整加载，超大群聊可按时间分批归档。
- 新规则不会修改以前生成的文件。分享前请检查消息原文、引用、发言者标识及附件。
  本地密钥缓存仍为敏感文件，不要放进导出目录、同步文件夹或分享包。

## 导出目录结构

```
<out>/
├── index.html                 # Web 版微信查看器（双击即可离线浏览）
├── assets/                    # app.js / style.css
├── data/
│   ├── account.json           # 账号信息
│   ├── contacts.json          # 相关会话和发言者的 username 与 display_name
│   ├── sessions.json          # 会话列表
│   ├── messages/<key>.json    # 每个会话的完整消息
│   ├── index.js               # 查看器数据（sessions + contacts）
│   └── messages/<key>.js      # 查看器按需加载的会话消息
├── markdown/<key>.md          # 每个会话一份 Markdown
└── media/
    ├── images/<会话>/<md5>.jpg|png|gif|webp|wxgf
    ├── videos/<会话>/<id>.mp4
    ├── voices/<会话>/<local_id>.mp3
    └── files/<会话>/<文件名>
```

消息 JSON 关键字段：

| 字段 | 说明 |
|---|---|
| `id` | 消息唯一 id：`<username>:<shard>:<local_id>` |
| `username` | 会话唯一 id（wxid / xxx@chatroom / ...） |
| `sender` | 发送者唯一 id（wxid），**与备注无关** |
| `sender_name` | 导出时的展示名（备注优先），仅供展示 |
| `type` | 归一化类型：text/image/voice/video/file/link/quote/forward/emoji/location/card/call/system/app/other |
| `type_code` | 数据库原始 `local_type` |
| `timestamp` | unix 秒 |
| `content` | 展示文本 |
| `raw` | 原始内容（解压后的文本 / XML） |
| `data` | 解析出的结构化字段（如文件大小、引用内容等） |
| `media` | 媒体引用：`{kind, md5/name/id, path(导出后的相对路径)}` |
| `is_self` | 是否本人发送 |

## 密钥与平台说明

- **Windows**：只读扫描 `Weixin.exe` 进程内存（`Config.Cipher` 对象 + cfg 主密钥），
  首次提取后写入 `~/.wechat_message/keys.json`。运行权限需不低于微信。
- **macOS**：微信 4.x 数据目录在
  `~/Library/Containers/com.tencent.xinWeChat/Data/Documents/xwechat_files/<account>/`，
  kvcomm 在 `.../Documents/app_data/net/kvcomm/`。详细权限与密钥提取说明见下方
  「macOS 说明」。
- 每次读取都会用页 1 的 HMAC 校验缓存密钥；新增数据库分片时优先用缓存的主密钥派生，
  派生失败才重新扫描。
- 微信 4.x 语音为 SILK 格式，使用随包的 `silkdec` 解码后转 mp3。

## macOS 说明

以下结论在 macOS 26.1 (arm64) + 微信 4.2 上实测（官方 Hardened Runtime 签名）。

### 1. 权限：不要直接改官方微信

官方 `WeChat.app` 是 Hardened Runtime 签名（`flags=0x10000(runtime)`，
`TeamIdentifier=5A4RE8SF68`）。当 SIP enabled 时，`task_for_pid` 对没有
`get-task-allow` 的进程会被内核 AMFI 拒绝，即使 root / 普通用户已授予
Terminal「开发者工具」权限也返回 `kern_return=5`；同时微信 4.2 进程内存中已
不再以 `x'<key><salt>'` 字符串保存密钥，`find_all_keys_macos` 内存扫描器可能
匹配到 0 个密钥。

推荐的安全做法是**只操作副本，不碰官方 App**：

```bash
DST=/tmp/WeChatResigned.app
ditto /Applications/WeChat.app "$DST"

# 保留原 entitlements 并加上 get-task-allow（示例用 plistlib 修改）
codesign -d --entitlements :- /Applications/WeChat.app > /tmp/wechat_ent.plist 2>/dev/null
python3 - <<'PY'
import plistlib
p = "/tmp/wechat_ent.plist"
raw = open(p, "rb").read()
obj = plistlib.loads(raw[raw.find(b"<?xml"):])
obj["com.apple.security.get-task-allow"] = True
with open(p, "wb") as f:
    plistlib.dump(obj, f, fmt=plistlib.FMT_XML)
PY

codesign --force --sign - --entitlements /tmp/wechat_ent.plist "$DST"
chmod -R a-w "$DST"   # 防止运行期间被微信自动更新改写
```

退出官方微信后启动副本（`open -n "$DST"`）。副本与官方共用同一个数据目录；
用完退出并删除副本，再打开官方微信登录即可，官方 App 始终原样保留。

> `wechat-message resign-macos` 也可以原地重签名 `/Applications/WeChat.app`，
> 但会修改官方 App：需要退出并重新登录，且可能使 TCC 授权（截图/麦克风/摄像头）
> 失效，需要 `tccutil reset` 后重新授权。微信自动更新会恢复官方签名。能用副本
> 方案时优先用副本。
>
> 另一条路是在恢复模式关闭 SIP（`csrutil disable`），之后 root/内存扫描可用；
> 不推荐，会全局降低系统安全性。

### 2. 数据库密钥：LLDB hook `CCKeyDerivationPBKDF`

副本已是 ad-hoc 非 Hardened Runtime，普通用户即可 attach。因为 4.2 内存里没有
明文 `x'<key><salt>'`，需要用随包的 `wechat_message/bin/macos_pbkdf_hook.py`
在微信启动/登录阶段 hook `CCKeyDerivationPBKDF`，捕获主密钥 + salt：

```bash
lldb -w -n WeChat --batch \
  -o "command script import /path/to/wechat_message/bin/macos_pbkdf_hook.py" \
  -o "process continue" &
open -n /tmp/WeChatResigned.app
# 在副本窗口里登录；捕获结果写入 /tmp/wx_pbkdf_capture.txt
```

捕获文件每行格式为：

```
<rounds> <prf> <master_key_hex> <salt_hex>
```

`rounds=256000`、`prf=5`(SHA512) 的记录即为 SQLCipher 密钥派生调用：32 字节
`master_key` + 16 字节 `salt`。每个数据库的页密钥为
`PBKDF2-HMAC-SHA512(master_key, salt, 256000, 32)`，可用 `crypto.verify_key`
通过页 1 的 HMAC 校验。实测 21/21 个库全部校验通过，`PRAGMA quick_check` 正常。

拿到主密钥后，按 `~/.wechat_message/keys.json` 格式缓存（`master_key` 与各
`db_keys`），之后读取/解密/导出都不需要 root 或微信运行。截获完成后退出并删除
重签名副本即可，注意捕获文件里有密钥，用后删除。

### 3. 图片密钥：不需要 root，自动从 kvcomm 派生

本地 `msg/attach/**/Img/*.dat` 是加密文件（V2：头部 magic
`\x07\x08V2\x08\x07` + AES-ECB + 尾部 XOR），不是明文图片。图片密钥与数据库
密钥相互独立，由 macOS 的 kvcomm 目录派生：

```text
~/Library/Containers/com.tencent.xinWeChat/Data/Documents/app_data/net/kvcomm/
  key_<code>_*.statistic
```

读取文件名里的 `<code>`，计算：

- `image_aes = md5(str(code) + wxid).hexdigest()[:16]`
- `image_xor = code & 0xff`

并用 V2 `.dat` 第 `0x0F..0x1F` 的 16 字节密文块（AES-ECB 解密后应为
JPEG/PNG/GIF/WEBP/wxgf 头）反验候选。本项目 `keys.py` 会自动搜索 Windows 与
macOS 的 kvcomm 路径并尝试归一化 wxid / 原始账号目录名，因此无需 root。
实测 `code=2400272161`、wxid 去掉 `_xxxx` 后缀后命中，原图/中图/缩略图
均可正确解密；`.wxgf` 为微信 HEVC 容器，需要 ffmpeg 才能转换查看。
若 kvcomm 目录不存在，图片密钥无法按此方式派生（`keys.json` 可手动写入
`image_aes` / `image_xor` / `cfg_dword`）。

## 开发与测试

```bash
pip install -e ".[dev]"
pytest                               # 单元测试（无需微信数据）
WECHAT_MESSAGE_INTEGRATION=1 pytest tests/test_integration.py   # 真实数据集成测试
```
