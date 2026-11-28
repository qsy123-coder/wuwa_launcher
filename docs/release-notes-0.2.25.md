# 鸣潮 DX11 / DX12 双模式启动器 v0.2.25

发布日期：2026-11-26

## 修复：插帧已进进程但 Mod 不加载，启动器却报“共存检查通过”

PC114-0-039 的 0.2.24 诊断包（`_diag_pc114g`，21:47:36）：

```
nvidia-sm.txt  pid=11976 active=True windows=['InvisibleWindowClassNvPresent']
wwmi.txt       d3d11_log.txt: MISSING / log_level = disabled / mods: 1
startup.log    21:47:17.429 XXMI 重写了 d3dx.ini（log_level=disabled）
```

三个问题叠在一起：

1. Smooth Motion 的代理窗口在**首帧之后**才出现，启动器在模块刚加载时就探测，返回 `active=False`，所以整段插帧判定被跳过；
2. 探针用的是几十秒前的模块快照，`NvPresent64.dll` 即使后来加载也看不到；
3. E043 依赖 `d3d11_log.txt` 里的 `Hooking Quirk` 计数，而 XXMI 把 `log_level` 重写回 `disabled` 后根本没有日志，计数恒为 0。于是 `active=True` 时反而打印“共存检查通过”。
4. 同一份日志还证明 `overwrite_ini=false` 并不能阻止 XXMI 在启动约 1 秒后重写 `d3dx.ini` —— 0.2.18/0.2.24 单次写入的 150ms / `log_level=info` 都会被覆盖。

本版：

- 插帧探测移到 RenoDX add-on 注册之后，用实时模块列表，并在 3DMigoto 没有日志时最多再等 5 秒；
- 判定改为：
  - 3DMigoto 已初始化（`d3d11_log.txt` 有新增）且 `Hooking Quirk > 100` → E043；
  - 日志正常工作但 3DMigoto 没有写任何内容 → 直接 E043（原来要等 `Hooking Quirk > 100`，日志被关闭时永远等不到）；
  - 日志被关闭、拿不到任何证据 → **不报硬错误**，状态栏提示“无法确认 Mod 是否加载；看不到绿字就开『插帧共存』或关闭插帧”。工作正常的机器也可能关着日志，硬报 E043 会误伤；
- 只有 `migoto_started` 为真时才允许打印“共存检查通过”。

## 新增：插帧共存（把 3DMigoto 初始化提前）

- 设置 → 维护 → 「插帧共存（把 3DMigoto 初始化提前到 150ms）」，延迟可改为 250/300 等；
- 命令行：`--coexist`、`--coexist-delay 150`；
- 配置：`coexist`、`coexist_delay_ms`；
- 启动时在 `d3dx.ini` 旁挂一个守护线程，XXMI 每次重写后 150ms 内把 `[System] dll_initialization_delay` 和 `[Logging] log_level` 压回去，直到游戏进程启动完成（120 秒后自动退出）。

## 诊断包

- `wwmi.txt` 现在读取 `[System]`，能看到真正的 `dll_initialization_delay`；
- `wwmi.txt` 增加 `launcher coexist` 与延迟值。
