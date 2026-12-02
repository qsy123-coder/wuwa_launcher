# 鸣潮 DX11 / DX12 三模式启动器 v0.5.9

发布日期：2026-12-02

## 进游戏之后新装 Mod 也能直接描述，不用重启

0.5.8 已经能绕过 Timbre 的进程闸门，但实测发现：**游戏进入世界后**，
Timbre 的自动 intake 会停在 `found its install at ...`，不再继续；窗口最小化、
隐藏、暂停游戏都不能让它恢复。继续追下来，限制不在日志那一侧：

- Timbre 的后端在入世界后仍然会响应它自己的 IPC 命令 `describe_library`；
- 自动 intake 只是启动时的一次任务，渲染线程活着时它不会触发。

所以 0.5.9 把「等 Timbre 的日志」换成「直接调用 Timbre 的命令」：

1. 影子 Timbre 启动时追加
   `WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS=--remote-debugging-port=<空闲端口>`；
2. 通过 `http://127.0.0.1:<port>/json` 找到 `http://tauri.localhost/` 页面；
3. 用内置的最小 WebSocket 客户端执行
   `window.__TAURI_INTERNALS__.invoke("describe_library", undefined, { headers: { "timbre-game": "wuwa" } })`；
4. 结果里的 `written` / `already` 为 0 时重试，非 0 就把影子库里的
   `overtone.mod.toml` / `.overtone` 写回真实 Mod；
5. 桥接随后同步 `overtone.profile.toml`，Overtone 观察文件变化并在 Present 里热换。

原有的「监听 timbre.log」保留为回退：DevTools 端口不可用、Timbre 版本变化或
页面没起来时仍走旧路径，游戏未运行时旧路径本来就快。

## 实测

真实游戏运行中（Client PID 40748，已进世界并持续渲染），从 Mods 目录新增一个
内容不同的角色 Mod：

| 步骤 | 结果 |
|---|---|
| 桥接检测到新 Mod | +1，约 0.3 秒 |
| Timbre 启动 + Frida patch | `scan=True gate=True` |
| `describe_library` | `written=1 already=0 refused=[]`，约 2.0 秒（从启动算 6.7 秒） |
| 写回 `overtone.mod.toml` | 成功 |
| profile 同步 | `profile 10->11` |
| Overtone 热重载 | `reload the library moved: overtone.profile.toml`，swap 4.0 ms，`serial=11` |

游戏进程全程存活，没有重启；窗口在描述期间保持最小化/隐藏，结束后恢复。

## 其它修正

- **描述仓库（vault）恢复后不再重复排队**：`vault_pass` 在同一轮里刚恢复出
  `overtone.mod.toml` 的 Mod，不再被当成「未描述」送进 Timbre。
- **写回容忍共享冲突**：live 文件已存在且内容一致时直接跳过；被运行中的
  Overtone 占用时最多重试 4 次，仍被占用则保留现有描述，不再把整次导入判失败。
- 该路径不需要新增 Python 依赖：WebSocket 客户端是标准库实现。

## 依赖与权限

- 仍然随包携带 **Frida 17.30**；
- 最小化游戏窗口需要启动器/桥接以管理员权限运行（正常双击启动器会自动提权）；
  如果用户拒绝 UAC，DevTools 描述仍然可用，只是窗口闸门无法解除。

## 说明

- Timbre 26.1114.0 的 `describe_library`、`timbre-game` 头与 `0x192B18A` 偏移
  都在代码里做了命中校验；版本升级后如果这些前置条件不再成立，会自动回退到
  旧的日志等待路径，不会把游戏或 Timbre 弄坏。
- 纯辅助 Mod（RabbitFX、UID 隐藏等）仍然无法被 Timbre 描述，这是 Timbre
  自身的限制。
