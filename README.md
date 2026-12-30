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

## 导出目录结构

```
<out>/
├── index.html                 # Web 版微信查看器（双击即可离线浏览）
├── assets/                    # app.js / style.css
├── data/
│   ├── account.json           # 账号信息
│   ├── contacts.json          # 联系人（wxid -> 昵称/备注/...）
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
- **macOS**：调用随包分发的 `find_all_keys_macos` 扫描器（需 `sudo`）；若
  `task_for_pid` 失败，先运行 `wechat-message resign-macos` 重签名微信并重启。
  macOS 的图片 AES 密钥提取留待 Mac 环境实测后完善（目前 macOS 上图片会标为未导出）。
- 每次读取都会用页 1 的 HMAC 校验缓存密钥；新增数据库分片时优先用缓存的主密钥派生，
  派生失败才重新扫描。
- 微信 4.x 语音为 SILK 格式，使用随包的 `silkdec` 解码后转 mp3。

## 开发与测试

```bash
pip install -e ".[dev]"
pytest                               # 单元测试（无需微信数据）
WECHAT_MESSAGE_INTEGRATION=1 pytest tests/test_integration.py   # 真实数据集成测试
```
