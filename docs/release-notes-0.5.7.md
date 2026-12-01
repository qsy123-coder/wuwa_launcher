# 鸣潮 DX11 / DX12 三模式启动器 v0.5.7

发布日期：2026-12-02

## 游戏运行中新装 Mod 现在能描述并上屏了

0.5.6 的桥接已经能把 勾选/取消/删除 热同步进 profile；剩下的问题是
**新装、尚未被 Timbre 描述过的 Mod**。进游戏实测定位到 native runtime 的两道闸门：

1. **进程扫描**：`timbre.exe+0xB728CD` 的进程枚举辅助函数在游戏运行时返回 1。
   用 Frida 在 `onLeave` 把返回值改成 0 后，已描述的 Mod 可以正常 `intake`。
2. **游戏窗口**：即使进程闸门被绕过，游戏窗口在前台/可见时 native runtime 仍然
   不做新 Mod 的描述；把游戏窗口**最小化**后，描述立即开始并完成。

0.5.7 的组合方案：

- 桥接在需要描述新 Mod 时，用 `ShowWindow(SW_MINIMIZE)` 最小化游戏主窗口；
- 用 Frida 启动 Timbre：
  - hook `timbre.exe+0xB728CD`，强制返回 0（校验 4 字节 prologue，版本不符则不 hook）；
  - 把 `ws2_32!getaddrinfo` 替换为立即返回 `EAI_FAIL`，避免 release/roster 检查卡网络；
- 描述完成后杀掉本次 Timbre，`SW_RESTORE` 恢复游戏窗口；
- 整个过程窗口大约最小化 **1–3 秒**，游戏不会退出。

## 实测

真实游戏运行中（Client PID 21932），新 Mod（爱弥斯誓约副本，无 `overtone.mod.toml`）：

| 步骤 | 结果 |
|---|---|
| Timbre `intake` | `taking in` → `took 1 drops in: 1 described`，约 0.3–1.3 秒 |
| 生成 `overtone.mod.toml` | 是 |
| profile / Overtone Home | 桥接随后写 profile，Overtone 热重载 |
| 游戏进程 | 全程存活；窗口在描述后恢复 |
| 整个导入（含 Frida 启动/窗口切换） | 约 3–5 秒（首次 Frida 注入可能到 10–25 秒） |

## 依赖与权限

- 启动器现在随包携带 **Frida 17.30**（Nuitka 打包已包含 `frida` 包）；
- 最小化游戏窗口需要启动器/桥接以**管理员权限**运行（正常双击启动器会自动提权）；
  如果用户拒绝 UAC，勾选/删除仍然可用，但新 Mod 的窗口闸门无法解除，描述会失败。

## 使用

1. 打开 0.5.7 启动器（自动提权），桥接自动等待游戏；
2. 任意方式启动 DX12 Overtone；
3. JASM 浮窗装新 Mod：窗口会短暂最小化 1–3 秒，然后恢复，Home 出现新 Mod；
4. 勾选/取消/删除仍按 0.5.6 的方式即时同步。

## 说明

- Timbre 版本升级后如果 `0xB728CD` 处的 prologue 变化，Frida hook 会自动跳过，
  新 Mod 描述退化为“关游戏后导入”；日志会写 `scan=false`。
- 辅助 Mod（RabbitFX、UID 隐藏等）仍然无法描述，这是 Timbre 自身限制。
