# 鸣潮 DX11 / DX12 双模式启动器 v0.2.8

发布日期：2026-11-25

## 修复：启动器每次 DX11 启动前强制限制 DLSS5 性能参数

0.2.7 的 `[RenoDX.DLSS5]` 种子只在“安装/一键修复且配置段缺失或不兼容”时写入。用户把面板里的
`叠加通道数` 调回 2/3/4、或把 `分辨率` 拉到完整/100% 后，启动器会原样复用这份配置，于是：

```
NR effective settings: passes=2 / resolution_scale=1
D3D11 bridge lost: three stalled Direct3D 12 submissions within 60 s
NR 帧与游戏原生 DLSS 帧交替 → 画面闪
```

0.2.8 在 `Dx11Launcher` 通过 XXMI 启动前，读取 `WWMI\reshade\ReShade.ini` 并强制执行：

```ini
NRPasses=1
NRResolutionScale=0.6
```

- 只在数值超出上限时改写，缺失时补写；用户的强度、外观、预设、阴影/色相/高光等参数不动。
- 文件只读时会先解除只读再写。
- 每次 DX11 启动都会检查，不用等“一键修复”；改回 100%/2 层只影响当前局，下次启动会被压回安全值。

## 背景

- 2560×1600 + 2 层以上 NR 时，D3D12 提交很容易超过 500 ms；watchdog 释放 D3D11 等待后，
  该帧保留游戏 DLSS 输出，下一帧又走 NR，形成逐帧交替闪烁。
- `passes=1`、`resolution_scale=0.6`（输入 1536×960）在 RTX 4060 Laptop 上实测 0 次
  `bridge_timeout/bridge_lost`，`submitted` 与 `presents` 基本相等。

## 验证

- 90 项单元测试通过，新增：
  - `clamp_performance` 将 `NRPasses=3`/`NRResolutionScale=1` 压到 `1`/`0.6`，保留其他外观键；
  - 缺失键补写；
  - 无 `[RenoDX.DLSS5]` 段时不改动。
- 打包验证：payload 内仍然只有一个 `renodx-dlss5.addon64`（v7.5.0-rc2 中文版）+ 通用
  `nvngx_dlssnr.dll`。

## 升级

- 覆盖安装，保留 `data\`；0.2.8 的启动路径会直接 clamp，不需要手动改配置。
- 如果你坚持要用更高分辨率/多层，请自行承担 `D3D11 bridge lost` 导致的闪烁；启动器仍会限制回
  `1`/`0.6`。
