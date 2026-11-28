# 鸣潮 DX11 / DX12 双模式启动器 v0.2.23

发布日期：2026-11-26

## 修复：3DMigoto 日志被关掉时，启动器误判“未初始化”

PC114-0-039 的 `wwmi.txt`：

```
d3dx.ini[logging] log_level = disabled
d3d11_log.txt: MISSING
mods: 1
```

`log_level=disabled` 时 3DMigoto 根本不写 `d3d11_log.txt`，而启动器把“日志没有新增”当成“3DMigoto 没起来”，之前的判断全部失真。

本版：

- DX11 启动前检查 `[Logging] log_level`，若为 `disabled/none/off/0` 则改回 `info`（原文件备份为 `d3dx.ini.before-logging`，只改一次）；
- 未显式配置（无该键）时**不动**用户文件；
- 日志被关闭且无法改写时，状态栏改为 `3DMigoto 日志被关闭，无法判断是否注入`，不再误报。
