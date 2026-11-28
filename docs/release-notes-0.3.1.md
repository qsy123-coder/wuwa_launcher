# 鸣潮 DX11 / DX12 三模式启动器 v0.3.1

发布日期：2026-11-28

## 三种模式接入 ReShade 滤镜

启动前把 Shader/贴图搜索路径与预设写进当前模式的 `ReShade.ini`：

| 模式 | ReShade 代理 | 配置 |
|---|---|---|
| DX11 | XXMI 的 `WWMI\reshade\d3d12.dll` | `WWMI\reshade\ReShade.ini` |
| DX12 | `Win64\dxgi.dll` | `Win64\ReShade.ini` |
| DX12 Overtone | `Win64\dxgi.reshade.dll` | `Win64\ReShade.ini` |

行为：

- 保留文件里已有的 `EffectSearchPaths` / `TextureSearchPaths`，只追加缺失的目录；
- 预设为空时不动已有 `PresetPath`，选了预设才写入；
- 默认扫描 `WWMI\reshade\reshade-shaders\Shaders`、`WWMI\reshade\presets`、
  `Win64\presets` 与当前 `PresetPath` 同目录（一次能列出预设包里的全部 .ini）；
- DX12 之前只写 `PerformanceMode`/`AddonPath` 的极简 `ReShade.ini`，现在会补齐
  shader 路径，否则进游戏看不到任何滤镜。

## Overtone 链式加载（实验）

Overtone 占用 `dxgi.dll`/`d3d12.dll`，ReShade 以 `dxgi.reshade.dll` 的命名链在宿主
之后加载（Overtone 的 `<base>.reshade.dll` 约定）。切换 Overtone 时由计划安装，
切回 DX11/DX12 时移除；关闭「Overtone 模式链式加载 ReShade」则完全不部署。

## 设置与命令行

- 设置页新增「滤镜」标签：启用开关、预设下拉框、额外 Shaders/预设目录、
  Overtone 链式开关。
- 命令行：`--reshade` / `--no-reshade`、`--preset <名字|路径>`、
  `--reshade-shaders`、`--reshade-presets`、`--no-reshade-chain`、`--filters`。

## 默认值

`reshade_enabled` 与 `reshade_overtone_chain` 默认开启。只想保持原样时：

```powershell
wuwa-dx12-launcher --no-reshade
```

或取消设置页的「启用 ReShade 滤镜」。

## 验证

- 全量测试 158 项通过（新增 `tests/test_reshade_filters.py` 10 项）。
- 真机：识别 `WWMI\reshade\reshade-shaders\Shaders`，列出当前预设包同目录的
  35 个预设；`--status` 的 Overtone 链计划包含 `dxgi.reshade.dll`。

## 修正：Overtone 链式滤镜掉帧 / 人物残影

真机测试发现 Overtone + 重预设（`3 best柔和版`：MXAO、SuperDepth3D、Bloom、
FakeHDR、Gaussian、Sharpen）从 120+ 掉到 70 左右，人物移动时身上挂着一层跟不上
的滤镜。

原因：链在 Overtone 后面的 ReShade 拿不到 mod 角色的深度，深度类效果按上一帧
深度采样；同时 6-7 个全屏 pass 在 DX12 下成本明显高于 DX11。

处理：

- 新增 `WuWa Overtone Light` 预设，只含 Clarity / Vibrance / LumaSharpen /
  Levels；
- Overtone 链式启动时默认使用该预设，并写 `PerformanceMode=1`、
  `SkipLoadingDisabledEffects=1`；
- 设置页新增「Overtone 链式时使用轻量预设」开关；CLI `--no-reshade-light`
  可关闭；
- 原预设继续用于 DX11 与普通 DX12。
