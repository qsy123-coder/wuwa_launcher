# 鸣潮 DX11 / DX12 双模式启动器 v0.2.21

发布日期：2026-11-26

## 新增：3DMigoto 未初始化会被直接报出来

`d3d11.dll` 被注入 ≠ 3DMigoto 正常工作。缺少/读不到 `d3dx.ini` 时，模块照样加载，但没有 hook、没有日志、没有绿字，启动器却显示“已启动”。

本版在启动后检查 `d3d11_log.txt` 是否有新增：

- 有新增：正常；
- 无新增/文件不存在：日志 WARNING `3DMigoto 没有初始化（d3d11_log.txt 无新增）`，状态栏提示导出诊断。

## 新增诊断：`wwmi.txt`

一次导出即可看到：

- `d3d11.dll` / `d3dx.ini` / `d3d11_log.txt` / `Core\WWMI` / `reshade\*` / `Mods` 的存在性与大小；
- `d3dx.ini` 的 `[Loader] loader`、`[Logging] log_level`、`dll_initialization_delay`；
- **Mod 数量与名称**（0 就是没装 mod）。

PC114-0-039 的情况：`Mods` 里 0 个 mod，所以从来没有绿字，与插帧无关。
