# 鸣潮 DX11 / DX12 双模式启动器 v0.2.26

发布日期：2026-11-26

## 修复：0.2.25 把已经初始化成功的 3DMigoto 判成「没有初始化」并杀掉了游戏

PC114-0-039 的 0.2.25 诊断包（22:25:31 导出）：

```
22:24:58.630 WARNING 检测到插帧已进入游戏进程: 窗口类=InvisibleWindowClassNvPresent；3DMigoto 没有初始化
22:24:58.630 ERROR   [E043] ... Mod 无法加载

d3d11_log.txt:
D3D11 DLL starting init - v 1.3.3.0 - Thu Nov 26 22:24:57 2026
Delaying DLL initialization by 150ms...
  Successfully installed IDXGIFactory2->CreateSwapChainForHwnd hook.
***  D3D11 DLL successfully initialized.  ***
Hooking Quirk: Unexpected call back = 0
```

3DMigoto 在 22:24:57 就已经初始化并装好了交换链 hook，延迟 150 生效，`Hooking Quirk` 为 0。启动器在 22:24:58 却判断「没有初始化」，抛出 E043 并结束进程，游戏根本没跑到第一次 Present / 加载 Mod。

误判有两个原因：

1. **日志被重建**：3DMigoto 每次启动会重建 `d3d11_log.txt`。旧文件约 65 KB，新文件从 0 开始，判据 `new_size > old_size` 在新文件长回 65 KB 之前一直是 false；
2. **日志是缓冲的**：`[Logging] unbuffered = 0` 时 DLL 已经初始化，文件却要到退出时才落盘。

本版：

- 初始化判定改为比较 `(size, mtime)` 是否变化，文件被重建/变小也算已初始化；
- 启动时把 `[Logging] unbuffered` 设为 `1`（连同 `log_level=info`），每行立即落盘；共存守护线程同样会把它压回去；
- 插帧已进进程但还没有 3DMigoto 日志时，最多等 **30 秒** 让 3DMigoto 完成初始化，再决定是否报 E043；
- 仍然只在「已初始化 + `Hooking Quirk > 100`」或「日志正常但无任何新增」时报 E043。

## 现场判读

新诊断包的 `wwmi.txt` 应同时出现：

```
d3dx.ini[system] dll_initialization_delay = 150
d3dx.ini[logging] log_level = info
d3dx.ini[logging] unbuffered = 1
launcher coexist: True delay_ms=150
```

`d3d11_log.txt` 里应有 `D3D11 DLL successfully initialized` 和
`Successfully installed IDXGIFactory2->CreateSwapChainForHwnd hook`。
