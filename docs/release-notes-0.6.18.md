# 鸣潮 DX11 / DX12 三模式启动器 v0.6.18（DX12 Overtone DLSS5 NR）

发布日期：2026-12-31

## DX12 Overtone 接入 DLSS5 NR

第二个启动方式（DX12 Overtone）通过 Overtone 的 `<base>.reshade.dll` 链式约定加载
ReShade 6.8+ Full Add-on，并运行 Lecram **DLSS5 NR v11**（build v15.6.67，DLSS
310.9.16）。文件部署在游戏 `Win64`：

- `dxgi.reshade.dll`（payload 内 ReShade `dx12\dxgi.dll` 改名链入）
- `ReShade.ini`（`[ADDON] AddonPath=.`，不启用滤镜/预设）
- `dlss5-nr.addon64` + `dlss5-nr.build.json`
- `nvngx_dlssnr.dll`：按显卡代际自动选择
  - RTX 50 系：50 系运行时，不带 MFG add-on；
  - RTX 20/30/40 系：20-30-40 系运行时 + `renodx-mfgunlock.addon64`（6 倍帧生成）；
  - 非 RTX / 识别不到显卡：跳过 DLSS5 文件，Overtone 正常启动。
- 新增配置项：`overtone_dlss5_enabled`（默认 true）、
  `overtone_dlss5_generation`（`auto|20-30-40|50|off`）、
  `overtone_mfg_unlock`（默认 true）。

### DLSS 面板默认快捷键改为小键盘 Insert

DLSS 5 NR 面板走 ReShade 覆盖层打开，而 Overtone 自己的覆盖层也用 Home，两者会抢键。
现在 Overtone / DX12 的 `ReShade.ini` 种子默认写入 `[INPUT] KeyOverlay=45,0,0,0`
（Insert，小键盘 NumLock 关闭时按 Insert/Numpad 0），不再使用 Home；
旧版本生成的 `KeyOverlay=36,0,0,0` 会在启动/切换 Overtone 时自动迁移为 Insert，
用户自己改过的其它按键保持不变。

### 模式切换与冲突隔离

- 原生 Timbre 部署链路（`native_deploy`、`_launch_native`、`_switch_native_overtone`）
  在部署 Overtone 5 个文件后幂等补齐 DLSS5 组件；只补缺不覆盖，`ReShade.ini` 中
  DLSS5 自己的设置保留。
- 切到 DX11 / DX12 时从 `Win64` 移除 `dxgi.reshade.dll`、`d3d12.reshade.dll`、
  `dlss5-nr.addon64`、`nvngx_dlssnr.dll`、`renodx-mfgunlock.addon64`、`MFGAdaUnlock.*`
  等全部 Overtone DLSS5 文件，避免两个 NR add-on / ReShade 冲突。
- 冲突清理新增对 `dlss5-nr`、`033-nr` 等外来 NR add-on 的移走处理。
- 诊断包新增 `Win64\ReShade.ini`、`dlss5-nr.build.json`、`MFGAdaUnlock.ini`。
- 构建：`tools/build_payload.py` 支持 `--dlss5-nr-dir`（默认 `assets\dlss5-nr`），
  payload 新增 `payload\dlss5-nr\`；`build_portable.ps1` / `build_release.ps1` 支持
  `-Dlss5NrDir`。

## 验证

- 单元测试：686 个全部通过（新增 `tests/test_overtone_dlss5.py` 15 个用例 +
  `tests/test_build_payload.py` 1 个用例：代际选择、MFG 开关、extras plan/幂等部署、
  ReShade.ini 保留、DX11/DX12 清理、原生切换接线、payload 打包）。
- payload 构建：`dlss5-nr: 5/5 files` 写入 `payload\dlss5-nr\` 并进入
  `manifest.json`。
- 真实启动验收（打包版 `WuWaLauncher-Standard.exe`，隔离 `%APPDATA%` /
  `%LOCALAPPDATA%` / `%USERPROFILE%` + 假游戏目录，`--no-launch`）：
  - `--switch overtone` 成功，Win64 出现 Overtone 5 文件 + `dxgi.reshade.dll` +
    `ReShade.ini` + `dlss5-nr.addon64` + `dlss5-nr.build.json` +
    `nvngx_dlssnr.dll` + `renodx-mfgunlock.addon64`；本机 RTX 4060 自动选中
    20-30-40 系运行时（SHA-256 `cdfa6c1e…`）；
  - `--switch dx11` → `--switch dx12` → `--switch overtone` 往返均成功，
    切到 DX11/DX12 后 `dxgi.reshade.dll`、`ReShade.ini` 与全部 DLSS5 文件已移除，
    切回 Overtone 重新部署完整、哈希一致；
- 真实游戏内启动（打包版 `WuWaLauncher-Standard.exe --switch overtone`，真实游戏目录）：
  - Timbre 原生部署成功（`deploy_runtime` 识别 `dxgi.reshade.dll` 为
    “ReShade, at dxgi.dll: loads after Overtone”），Overtone 26.1224.0 注入
    `Client-Win64-Shipping.exe`（PID 37488），游戏窗口“鸣潮”正常进入主界面，
    画面可见 Overtone 衣柜覆盖层；
  - `Win64\ReShade.log`：ReShade 6.8.0.3 从 `dxgi.reshade.dll` 加载；注册
    `DLSS5 NR v15.6.67.3000` 与 `MFG Unlock v1.13.0.0`；
    `NR-RUNTIME v2 ready=1`、`sha256=cdfa6c1e…`（本机 RTX 4060 的 20-30-40 运行时）、
    `kernels=sm_75,sm_86,sm_89,sm_120`；`NR-NGX evaluate_count evaluates=768 failed=0`；
    MFG Unlock 安装 4 个 `sl.interposer.dll` hook，最高 6x 帧生成生效；
  - 日志中 `NR-FAULT ... rip=TPShell64.dll ... nr=0` 为反作弊壳自身异常，未导致游戏退出，
    游戏进程保持响应。
