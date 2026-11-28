# 鸣潮 DX11 / DX12 双模式启动器 v0.2.7

发布日期：2026-11-25

## 内置 DLSS5 神经渲染

- payload 现在内置 **RenoDX DLSS5 v7.5.0-rc2 中文版**（`renodx-dlss5.addon64`，SHA256
  `11a32eaac9d2ee8edbe8f33b6d8e0f17b8941c080a6c50789d5316165bc5ec6a`），并配套
  **通用 `nvngx_dlssnr.dll`**（SHA256 `ff852a5de290044bf46db46cfcd1ec319236879dcd7b0d11567d1682a7779d86`）。
- 每个 XXMI 目录只保留 **一个** DLSS 神经渲染插件；旧的 `renodx-dlss.addon64`、
  `renodx-dlss5` v10.8、`dlss5-feed*`、`OptiScaler*` 均不再随包分发。

## 安装前清理旧环境

`首次准备` / `一键修复` 会先清理可能和 XXMI 注入链冲突的旧文件，全部**先备份再移除**：

- 游戏 `Win64`：
  - `dxgi.dll`、`d3d12.dll`、`d3d11.dll`、`d3d9.dll`、`winmm.dll`、`version.dll`、
    `dinput8.dll`、`dsound.dll`、`dbghelp.dll`、`opengl32.dll`、`ReShade*.dll`
  - `ReShade.ini`、`ReShadePreset.ini`、`d3dx.ini`、`d3dx_user.ini`、`OptiScaler.ini`、`dlss5-feed.ini`
  - `reshade-shaders\`、`scripts\`、`OptiScaler\`、`dlss5-feed\`、`DLSS5-Feeder\`
  - 所有 `*.addon` / `*.addon64`
- XXMI `WWMI\reshade`：
  - 旧 `renodx-dlss*.addon64`、`dlss5-feed*.addon64`、`OptiScaler*`
  - `reshade-shaders\Shaders\DLSS5_Feed.fx`

备份目录：`data\backups\<时间>-conflicts\`，内含 `manifest.json`。清理完成后才安装内置的
单一 DLSS5 插件和运行库。

## DLSS5 配置种子

- 缺失或旧版（`ConfigVersion=10`、含 `NRModel*` 权重键）的 `[RenoDX.DLSS5]` 会替换为：

```ini
[RenoDX.DLSS5]
ConfigVersion=8
NeuralUplift=1
NRChainedHistory=1
NRPasses=1
NRResolutionScale=0.6
```

- 这套值避免 v10.8 配置导致的启动挂死，也避免 3 层叠加 + 全分辨率触发
  `D3D11 bridge lost`（该错误会让 NR 在当次游戏会话里永久关闭）。
- 已经是 v7.5 兼容配置的目录保留用户自己的外观参数，不覆盖。

## 验证

- 86 项单元测试通过，新增：
  - `test_dlss5_config.py`：旧 10.8 段替换、兼容段保留、缺失段补种、force 重写。
  - `test_conflict_cleaner.py`：Win64/reshade 冲突备份移除、只保留一个 DLSS5 插件、
    第二次执行幂等、无关 addon 保留。
- 实机（RTX 4060 Laptop）验证 v7.5 + 通用 NR DLL：`NR-VERDICT state=ENGAGED`，
  `NR input 2304x1440`、`passes=1`，无 `bridge_lost`。

## 升级说明

- 直接覆盖安装，保留 `data\`；首次启动/一键修复会自动完成清理和插件安装。
- 旧版的 `data\XXMI\WWMI\reshade` 里多余插件会进入 `data\backups\<时间>-conflicts`，
  需要回退时从备份目录取回。
