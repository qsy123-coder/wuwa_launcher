# 鸣潮 DX11 / DX12 双模式启动器 v0.2.24

发布日期：2026-11-26

## 修复：日志开关被 XXMI 改回去

PC114-0-039 的 0.2.23 日志：

```
21:30:11.397  migoto-log: d3dx.ini: log_level -> info（备份 d3dx.ini.before-logging）
21:30:12.437  DX11: 3DMigoto 日志被关闭（log_level=disabled），无法判断是否注入
```

`XXMI Launcher Config.json` 里 `overwrite_ini = True`，XXMI 启动时会按自己的模板重写 `d3dx.ini`，我们写进文件的值 1 秒内就被还原。

本版把 `log_level=info` 同时写进 XXMI 的覆盖树：

```json
"d3dx_ini": { "logging": { "Logging": { "log_level": "info" } } }
```

这样 XXMI 自己重写出来的 `d3dx.ini` 也带着 `log_level = info`。若仍被覆盖，日志会明确写
`XXMI 重写了 d3dx.ini（log_level=disabled）`，不再含糊。
