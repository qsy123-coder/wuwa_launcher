# 鸣潮 DX11 / DX12 双模式启动器 v0.2.4

发布日期：2026-11-23

## 主要修复

### 设置页 WWMI 目录选择

- 浏览时选到 `...\WWMI\Mods`、`...\WWMI\Core`、启动器根目录或旧 XXMI 目录，不再直接弹“该目录缺少 d3dx.ini、Core\WWMI”：
  先按 `WWMI`、`XXMI\WWMI`、`data\XXMI\WWMI` 布局在所选目录、父目录和一级子目录里自动找回真正的 WWMI。
- 确实找不到时才弹窗，弹窗里写出“已检查：<路径>”，并可直接选择改用完整的内置 XXMI。
- 手动输入 XXMI 根目录也能保存（自动补成 `WWMI` 子目录）；每次选择都写入启动器日志，便于下次诊断。

### ReShade.ini 带开发机绝对路径

- 打包阶段会清除 `WWMI\reshade\ReShade.ini` 里的绝对 `EffectSearchPaths` / `TextureSearchPaths`、个人 `PresetPath` 和 `IntermediateCachePath`（此前带的是 `F:\XXMI\...`、`C:\Users\WINDOWS11\...`）。
- 已解压的旧安装也会在准备环境时自动修复：只替换指向不存在路径的绝对条目，相对路径和本机有效的绝对路径保留。
- 消除 ReShade.log 里的 `Failed to resolve search path 'F:\XXMI\...' with error code 3`，预设/shader 搜索路径恢复为相对路径。

### 每次启动都重装 DX11 计划

- `Engine.ini`、`UserEngine.ini`、`XXMI Launcher Config.json`、`d3dx.ini`、`d3dx_user.ini` 会被游戏或 XXMI 在每次运行时重写，哈希永远对不上。
  现在这些文件只校验“是否存在”，不再因为哈希不一致在每次开局前备份并重装整套 DX11 文件。
- 真正的模式资产（`dxgi.dll`、`d3d12.dll`、`dxcompiler.dll` 等）仍按 SHA-256 校验。

### Mod 导入

- 复用 `data\XXMI` 作为“已安装 XXMI”时，如果 `WWMI\Mods` 为空，也会从旧 XXMI 和 `%APPDATA%\XXMI Launcher\WWMI\Mods` 导入 Mod（与弹窗、说明文档的承诺一致）。

## 验证

- 74 项单元测试通过（新增 ReShade.ini 清洗、模式校验、WWMI 目录自动识别、复用导入用例）。
- 用真实 payload 的 ReShade.ini 验证：`F:\XXMI\...`、`F:\BaiduNetdiskDownload\...`、`C:\Users\WINDOWS11\...` 全部被改写为 `.\reshade-shaders\...` 或清空，BOM/CRLF 保留，重复执行无改动。
- 用户诊断包（神舟g8-ta7np，2026-11-23 18:15）复现：`data\XXMI\WWMI` 完整、游戏可正常启动，警告来自“浏览”选错目录；上述三处修复均对应该包中的证据。

## 已知限制

- 发布包未做代码签名，首次运行可能出现 SmartScreen 提示。
- 0.2.3 旧包不会自动获得这些修复；需要替换为新包，或手动把 `data\XXMI\WWMI\reshade\ReShade.ini` 里的绝对路径改成相对路径。
