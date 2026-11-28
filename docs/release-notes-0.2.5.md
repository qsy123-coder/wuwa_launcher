# 鸣潮 DX11 / DX12 双模式启动器 v0.2.5

发布日期：2026-11-23

## 主要修复

### DX12 切换因日志文件被占用而失败，回滚也失败

- 复现包：BF-202411131026（2026-11-23 19:12）。DX12 启动后 `Win64\wwmi_dx12_addon.log` 一直被占用，删除时报
  `PermissionError [WinError 32]`，导致 DX12 安装失败 → 回滚走同一个删除步骤也失败 → `Win64` 停在半转换状态
  （`dxgi.dll` 还在、`wwmi_dx12*` 缺一半）。
- 现在 `remove_path` 对占用文件重试 4 次；`ReShade.log`、`wwmi_dx12_addon.log`、`wwmi_dx12_addon.prev.log`、
  `wwmi_dx12_crash.log` 这类运行时日志即使删不掉也会跳过，不再中断切换或回滚。
- 校验不再把“残留的日志文件”算作 `未移除`，`dxgi.dll`、注入 DLL 等真正的模式资产仍然严格校验。

### 设置页允许保存不完整的 XXMI

- 该用户把 WWMI 指到 `E:\XXMI\WWMI`，但这套 XXMI 缺少 `WWMI\reshade\d3d12.dll`，DX11 启动必然失败；
  0.2.4 的保存只检查 `d3dx.ini` 与 `Core\WWMI`，所以放行了。
- 现在浏览、自动纠正、手动粘贴、点“保存”都会检查整套 XXMI（`d3dx.ini`、`d3d11.dll`、`reshade\d3d12.dll`、
  `XXMI Launcher.exe`）；缺哪一项会明确列出，并可直接改回完整的内置 XXMI。
- `is_xxmi_ready()` 与新的 `missing_xxmi_parts()` 共用同一份必需文件清单，不会再出现“校验通过但启动失败”。

### DX12 失败后的回滚体验

- 回滚期间锁定主按钮，避免用户在回滚还没结束时再点一次，产生两个线程同时安装/删除 `Win64` 文件。
- 回滚本身失败时，状态栏改为“自动回滚也失败了：… 请先关闭游戏和 XXMI，再点一键修复”，不再误报“已回到 DX11”。

### 诊断包

- 收集游戏 `Win64` 下的 `wwmi_dx12_addon.log`、`wwmi_dx12_addon.prev.log`、`wwmi_dx12_crash.log`，
  下次 DX12 启动失败可以直接从包里看到 add-on 的报错。

### 打包清理

- 构建 payload 时过滤 `*.bak`、`*.log.before-*`、`*.old`、`*.tmp`、`*.dmp` 等构建机残留。
  首轮 0.2.5 构建曾把 `nvngx_dlssnr.dll.sm120.bak`（165 MB）和 `ReShade.log.before-universal-*`（30 MB）
  一起打进包，现在不会了。

## 验证

- 77 项单元测试通过（新增：被占用日志不阻塞安装、残留日志不触发校验失败、XXMI 必需文件清单）。
- 复现包核对：`E:\XXMI\WWMI\reshade\d3d12.dll` 不存在；`summary.json` 中 `dx11_problems`/`dx12_problems`
  的“未移除 wwmi_dx12_addon.log”与新校验规则一致。

## 升级说明

- 旧包（0.2.3/0.2.4）遇到这个问题的机器：先结束所有游戏/XXMI 进程，删掉或改名
  `Win64\wwmi_dx12_addon.log`、`wwmi_dx12_addon.prev.log`，再点“一键修复”；或者直接用 0.2.5 覆盖。
- 0.2.5 会在启动准备时自动把配置从不完整的 XXMI 切回内置 `data\XXMI`。

## 已知限制

- 发布包未做代码签名，首次运行可能出现 SmartScreen 提示。
- Mod 从很长的路径导入时仍可能受 Windows MAX_PATH 限制；失败会在 `startup.log` 里列出具体文件。
