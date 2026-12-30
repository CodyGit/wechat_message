# 随包二进制与源码

## silkdec — 微信语音 SILK → PCM 解码器

- `silkdec.exe`（Windows x64，约 290 KB）：把微信语音 `VoiceInfo.voice_data`
  中的 SILK v3 流（`\x02#!SILK_V3` 头）解码为 16bit PCM（默认 24kHz 单声道）。
  用法：`silkdec in.silk out.pcm 24000`。
- 源码：`main_dec.c` + `skp_assert_stub.c`（来自 pilk 0.2.4 的 Silk SDK 解码循环，
  MIT / Silk SDK 许可）。macOS 上编译：

  ```bash
  cc -O2 -o silkdec main_dec.c skp_assert_stub.c
  chmod +x silkdec
  cp silkdec ../   # 或让 PATH 能找到，或设置 WECHAT_MESSAGE_SILKDEC
  ```

- 查找顺序：环境变量 `WECHAT_MESSAGE_SILKDEC` → 包内 `bin/silkdec`（Windows 上
  `silkdec.exe`）→ PATH。

## find_all_keys_macos — macOS 数据库密钥扫描器

- `find_all_keys_macos.arm64`（约 35 KB）：读取 WeChat 进程内存，匹配
  `x'<key><salt>'` 形式并输出 `all_keys.json`。需要 root（`sudo`），微信需允许
  `task_for_pid`（必要时用 `python -m wechat_message resign-macos` 重签名）。
- x86_64：用同目录 `find_all_keys_macos.c` 在 Mac 上编译：

  ```bash
  cc -O2 -o find_all_keys_macos.x86_64 find_all_keys_macos.c -framework Foundation
  ```
- 注意：WeChat 4.2（macOS）实测进程内存里已不再保留 `x'<key><salt>'` 字符串，
  该扫描器可能匹配到 0 个密钥；此时改用下面的 LLDB hook。

## macos_pbkdf_hook.py — macOS LLDB 启动 hook

在重签名副本（ad-hoc + `get-task-allow`，见主 README「macOS 说明」）启动/登录阶段
hook `CCKeyDerivationPBKDF`，把 `rounds=256000` 的 master key + salt 写入捕获文件：

```bash
lldb -w -n WeChat --batch \
  -o "command script import $PWD/wechat_message/bin/macos_pbkdf_hook.py" \
  -o "process continue"
```

随后打开微信副本并登录；捕获文件默认 `/tmp/wx_pbkdf_capture.txt`，每行格式为
`<rounds> <prf> <master_key_hex> <salt_hex>`。拿到主密钥后可用
`crypto.derive_key(master, salt)` 派生各库密钥并用 `crypto.verify_key` 校验。
