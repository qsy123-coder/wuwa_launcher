# 鸣潮 DX11 / DX12 双模式启动器 v0.2.22

发布日期：2026-11-26

## 移除：启动器自行注入（被反作弊禁止）

实测在真实游戏上 `VirtualAllocEx` 返回 `ERROR_ACCESS_DENIED`（ACE 反作弊保护进程），
进程启动后任何外部注入都不可能成功，包括启动器自己的。该回退路径已删除，避免“看起来修了其实没修”。

## 保留

- `3DMigoto 没有初始化（d3d11_log.txt 无新增）` 判定与状态栏提示；
- `wwmi.txt`（WWMI 目录结构、d3dx.ini 开关、Mod 数量）；
- `d3d11_log.txt` / `Wuthering Waves.log` 取尾部 2 MB；
- `nvidia-sm.txt` 的 NVIDIA App 每游戏状态（`DriverProfile`、`stateMaskFG/SR/RR`）。

## 现场取证要求

必须在**已装 Mod、开着插帧、且确实没有绿字**的机器上导出，且**游戏不能先关**。
PC114-0-039 的两次导出都不满足：`mods: 0`，游戏先退出再导出。
