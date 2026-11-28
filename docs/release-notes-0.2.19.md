# 鸣潮 DX11 / DX12 双模式启动器 v0.2.19

发布日期：2026-11-26

## 诊断包：补齐 Mod 层与 NVIDIA App 状态

PC114-0-039 的诊断包（0.2.18）只有 ReShade 日志，看不到 3DMigoto 是否拿到交换链，也看不到 App 里到底是哪一项插帧。本版补齐：

| 新增 | 位置 | 用途 |
|---|---|---|
| 3DMigoto 日志 | `logs/migoto/d3d11_log.txt` | 是否安装 `CreateSwapChainForHwnd` hook、`Hooking Quirk` 重入次数、mod 是否加载 |
| 游戏崩溃日志 | `logs/crash/CrashSightLog*` | 游戏 20 秒后退出时区分崩溃与手动关闭 |
| NVIDIA App 每游戏状态 | `nvidia-sm.txt` | `DriverProfile`（挂在哪个 exe）、`Disable_FG_Override`、`stateMaskFG/SR/RR` |

## 判读要点

- `stateMaskFG=1`：App 里的“AI 插帧”是 **DLSS 帧生成覆盖**，只在 DX12 生效；
- `DriverProfile` 必须是 `Client-Win64-Shipping.exe`；
- ReShade 日志出现 `CreateFeature was not intercepted` = 游戏的 DLSS 早于 hook 初始化（时序问题）；
- 导出诊断时**不要先关游戏**，否则进程探针与 3DMigoto 日志都不完整。
