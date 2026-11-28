# 鸣潮 DX11 / DX12 双模式启动器 v0.2.14

发布日期：2026-11-25

## 目标：50 系优先用 50 专用运行时，同时保留可恢复路径

诊断包 `PC114-...-193016` 显示，换到纯英文 `C:\XXMI` 后游戏仍在 swap chain
创建后约 1.5 秒退出。当前无法把问题只归到 50 运行时或自选 XXMI 其中之一：

- 18:15 能正常运行的那次是 **内置 XXMI + 通用运行时**；
- 之后失败的是 **自选 XXMI + 50 专用运行时**；
- 两个变量同时变了。

0.2.14 不再预先强制通用版，而是按“保留 50 专用版 → 内置 XXMI → 通用运行时”
的顺序自动降级：

1. 正常启动仍使用 50 系专用 `nvngx_dlssnr_50.dll`（`24F2D48E…`），
   避免通用版在 50 系上的 NR 闪烁。
2. 如果 DX11 启动后游戏立即退出（E021/E032）且当前是自选 XXMI：
   - 第一次失败：自动切到内置 `data\XXMI`，**运行时仍是 50 专用版**，
     重置 `conflicts-cleaned-*` 并重新准备。点“开始游戏”再试。
   - 如果内置 XXMI + 50 仍失败：写入 `data\force-universal-runtime`，
     把当前 XXMI 的 `nvngx_dlssnr.dll` 换成通用版 `FF852A5D…`，
     再重新准备。之后启动都使用通用版，直到删除该标记。
3. 保留 0.2.12 的非 ASCII 路径保护、2 秒存活检查和 E021 提示。

这样能区分两个变量：

- 内置 XXMI + 50 能启动 → 之前是自选 XXMI 的问题，50 运行时保留。
- 仍退出 → 50 专用包在这台 5070 上不可用，自动落到通用版；
  如果通用版仍有闪烁，再把 `NRResolutionScale` 降到 0.5 或关闭 NR 临时使用。

## 运行时文件

```text
payload\runtimes\nvngx_dlssnr_20-30.dll   6DAC1B40…  309,671,536 B
payload\runtimes\nvngx_dlssnr_40.dll      214FFC2B…  165,840,496 B
payload\runtimes\nvngx_dlssnr_50.dll      24F2D48E…  165,840,496 B
payload\runtimes\nvngx_dlssnr_universal.dll FF852A5D… 165,840,496 B
```

## 手动切换

强制通用版（不等待失败）：

```bat
type nul > "...\WuWaLauncher\data\force-universal-runtime"
```

恢复 50 专用版：

```bat
del "...\WuWaLauncher\data\force-universal-runtime"
```

然后点“一键修复”或重新启动，启动器会按显卡重新安装运行时。

## 验证

- `select_runtime("50")` 返回 50 专用版；存在 `force-universal-runtime`
  标记时返回通用版。
- 105+ 项单元测试通过。
- `--portable-check` 退出码 0。

## 升级

- 覆盖安装，保留 `data\`。
- 如果之前已经生成过 `data\force-universal-runtime`，会继续使用通用版；
  删掉该文件即可回到 50 专用版。
