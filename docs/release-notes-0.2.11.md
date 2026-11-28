# 鸣潮 DX11 / DX12 双模式启动器 v0.2.11

发布日期：2026-11-25

## 修复：不完整 XXMI 不再弹窗阻断，自动改用内置 XXMI

0.2.10 在自动补全失败时（目录只读、权限不足、目标路径异常）仍会弹
“XXMI 不完整”的确认框。用户看到的现象和 0.2.8 一样，误以为没有修复。

0.2.11 改为：

1. 选择或保存不完整 XXMI 时，仍先尝试从 `payload\XXMI` 补齐：
   - `WWMI\d3dx.ini`
   - `WWMI\d3d11.dll`
   - `WWMI\reshade\d3d12.dll`
   - `Resources\Bin\XXMI Launcher.exe`
2. 补齐成功：直接使用这套 XXMI，状态栏显示“已自动补全 XXMI”。
3. 补齐失败：**不再弹确认框**，自动把 WWMI 目录切到完整的
   `data\XXMI\WWMI`，状态栏显示“XXMI 不完整，已自动改用内置 XXMI”，
   保存照常完成。
4. 只有连内置 XXMI 都不可用时才报错。
5. `launcher.log` 记录完整原因：

```text
设置：XXMI 不完整 C:\...（缺少 reshade\d3d12.dll），尝试从内置 XXMI 自动补全
设置：自动补全 XXMI 失败 ...（仍缺少 reshade\d3d12.dll，已复制 0 个文件）
设置：XXMI 不完整 ...，自动改用内置 XXMI ...\data\XXMI\WWMI
```

## 修复：使用自选 XXMI 时 E032（未加载 WWMI/ReShade 模块）

诊断包 `PC114-...-185956` 显示 0.2.10 已经成功把
`C:\新建文件夹\XXMI\WWMI` 补全并保存，但启动 DX11 时报：

```text
[E032] 游戏进程未加载 WWMI/ReShade 模块
```

原因在自选 XXMI 的 `XXMI Launcher Config.json`：

```json
"game_folder": "C:\\Wuthering Waves\\Wuthering Waves Game",
"extra_libraries": "",
"extra_libraries_enabled": true
```

- `game_folder` 是旧的 C 盘安装，不是启动器配置的
  `Z:\网络游戏\鸣潮库洛版\Wuthering Waves Game`。
- `extra_libraries` 为空，XXMI 只注入了 `WWMI\d3d11.dll`，没有注入
  `WWMI\reshade\d3d12.dll`，所以 ReShade/DLSS5 不会进游戏。

0.2.11 在每次 DX11 启动前由 `_sync_xxmi_config()` 重写并签名：

```json
"importer_folder": "<当前 WWMI>",
"game_folder": "<当前游戏根目录>",
"extra_libraries_enabled": true,
"extra_libraries": "<当前 WWMI>\\reshade\\d3d12.dll",
"extra_libraries_signature": "<用该 XXMI 的 Security 私钥重新签名>"
```

同时保留 `deployed_migoto_signatures`，避免 XXMI 重新部署 importer。
这样自选 XXMI 和内置 XXMI 走同一条带签名的 ReShade 注入链。

## 仍然保留

- 按显卡选择 `nvngx_dlssnr.dll`：20/30、40、50、通用。
- 每次 DX11 启动前 `NRPasses<=1`、`NRResolutionScale<=0.6`、
  `NRLookStabilize=0`。
- 切换 XXMI 路径后重置 `data\conflicts-cleaned-*`，下一次准备把插件、
  运行时和 `[RenoDX.DLSS5]` 安装到新目录。

## 验证

- 101 项单元测试通过。
- 用真实 payload 模拟只带 WWMI 的目录：`repair_report()` 只复制
  `reshade\d3d12.dll`，`d3dx.ini`/`d3d11.dll` 保持用户原文件。
- 便携包冒烟：`WuWaLauncher-Standard.exe --portable-check` 退出码 0。

## 升级

- 覆盖安装，保留 `data\`。
- 务必确认运行的是 v0.2.11：窗口标题带 `v0.2.11`，或校验
  `WuWaLauncher-Standard.exe` 的 SHA256 与 `SHA256SUMS-0.2.11.txt` 一致。
