# 鸣潮 DX11 / DX12 双模式启动器 v0.2.3

发布日期：2026-11-23

## 主要修复

### 启动与诊断

- 新增进程级早期日志 `startup.log`，在 `Application()` 之前写入，任何导入/DLL 失败都会留下记录。
- 未捕获异常、线程异常、Tk 回调异常、原生崩溃都会写 `crash-<session>-<pid>.txt`，并保留 `last-run.json` 记录最后启动阶段。
- GUI“导出诊断”改为后台收集，导出完成后自动打开 zip 所在文件夹并选中文件。
- `--diagnose` 在应用初始化失败时仍会生成应急诊断包；新增 `--logs` 输出全部日志位置。
- 诊断包收集所有轮转日志、早期日志、崩溃记录、解释器/依赖/tkinter/环境变量（密钥脱敏）、系统/显卡/杀软/路径/写权限探测。

### XXMI 选择与 Mod

- 只有包含 `WWMI\d3dx.ini`、`WWMI\d3d11.dll`、`WWMI\reshade\d3d12.dll`、`Resources\Bin\XXMI Launcher.exe` 的 XXMI 才会被复用；不完整安装自动改用内置 `data\XXMI`。
- 自动从旧 XXMI（以及 `%APPDATA%\XXMI Launcher\WWMI\Mods`）导入 Mod 到 `data\XXMI\WWMI\Mods`，原目录不动。
- 强制 `wwmi_dir` 与 `xxmi_exe` 属于同一套 XXMI；不一致时自动重新准备。
- 设置页可同时接受 XXMI 根目录或 WWMI 目录；选择失败时明确列出缺少 `d3dx.ini` 还是 `Core\WWMI`。

### DX11 注入

- 修复“DX11 基线误冻结 DX12 ReShade `dxgi.dll`”，导致 `Another ReShade instance was already loaded`、`E032`、游戏闪退的问题。
- 切回 DX11 时自动移除 `Win64\dxgi.dll`、`ReShade.ini`、`wwmi_dx12*` 等 DX12 残留。
- 若仍检测到 ReShade 实例冲突，报 `E006` 并给出冲突文件路径和日志尾部。

### 游戏目录探测

- 使用 `GetLogicalDrives` 枚举所有已映射盘符（包含 `Z:` 等网络盘），不再只扫 C–H。
- 游戏目录探测失败时重试 3 次，避免云电脑刚恢复时 `Z:` 尚未就绪导致的瞬时 `E001`。

## 验证

- 62 项单元测试通过。
- 用真实 payload 中的 ReShade `dxgi.dll` 模拟 DX12→DX11 切换，验证基线清理、文件移除与计划校验。
- 云电脑（Windows 11 22631，RTX 4060，游戏位于映射盘 `Z:`）实测启动正常。

## 已知限制

- 发布包未做代码签名，首次运行可能出现 SmartScreen 提示。
- ReShade / RenoDX 版本由内置 payload 决定；使用外部 XXMI 时需保证其 `WWMI\reshade` 完整。
