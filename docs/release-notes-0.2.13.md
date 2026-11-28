# 鸣潮 DX11 / DX12 双模式启动器 v0.2.13

发布日期：2026-11-25

## 修复：RTX 5070 上游戏创建 swap chain 后立即退出

诊断包 `PC114-...-193016`（仍是 0.2.11，XXMI 已移到纯英文 `C:\XXMI`）显示：

```text
19:29:11  ReShade 6.8 loaded from C:\XXMI\WWMI\reshade\d3d12.dll
19:29:16  Registered add-on "DLSS 5 Neural Rendering"
19:29:16  swap chain 2560x1600 created
19:29:17  Unregistered add-on; Exiting
```

换到英文路径后仍是一样，说明不是中文路径单独导致。对比 18:15 能正常运行的那次：

- 那次用的是**通用** `nvngx_dlssnr.dll`（SHA `FF852A5D…`）。
- 之后 0.2.10/0.2.11 自动装了 **50 系专用** `nvngx_dlssnr_50.dll`（SHA `24F2D48E…`）。
- 50 系包在 RTX 5070 / 驱动 617.42 上出现设备初始化阶段直接结束进程，
  ReShade 来不及写 NR 初始化日志；通用版在 18:15 同机实测可运行。
  为排除该变量，50 系暂时改用通用版。

0.2.13 起：

1. **50 系暂时改用通用运行时** `nvngx_dlssnr_universal.dll`。
   `payload\runtimes\nvngx_dlssnr_50.dll` 仍保留，供单独测试；自动选择不再用它。
2. 启动失败（E021 游戏立即退出 / E032 未加载模块）且当前用的是自选 XXMI 时，
   自动切回 `data\XXMI`，重置 `conflicts-cleaned-*` 并重新准备内置环境
   （包括把运行时换成通用版）；准备完成后直接再点“开始游戏”。
3. 保留 0.2.12 的非 ASCII 路径保护与 2 秒存活检查。

## 保留

- 20/30、40 仍用各自的专用运行时。
- `_sync_xxmi_config()`：自选 XXMI 的 `game_folder`、`extra_libraries` 和签名。
- 每次 DX11 启动前 `NRPasses<=1`、`NRResolutionScale<=0.6`、
  `NRLookStabilize=0`。

## 验证

- 测试更新：`select_runtime("50")` 返回通用版；`test_dlss5_runtime` 同步。
- 104+ 项单元测试通过。
- `--portable-check` 退出码 0。

## 升级

- 覆盖安装，保留 `data\`。
- 第一次准备会把 `C:\XXMI\WWMI\reshade\nvngx_dlssnr.dll` 换成通用版
  `FF852A5D…`。
- 如果仍然 E021，启动器会自动切到内置 `data\XXMI` 再试；
  这样用的就是 18:15 已验证可运行的组合（内置 XXMI + 通用运行时）。
