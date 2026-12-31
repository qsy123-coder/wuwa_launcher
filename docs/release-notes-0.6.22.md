# 鸣潮 DX11 / DX12 三模式启动器 v0.6.22

发布日期：2027-01-01

## 修复 Overtone 26.1231 衣柜面板打不开（暂时停用链式 DLSS5）

上游 Overtone 26.1231（`standalone` 布局，`d3d12.dll` 为完整运行时）与链式
ReShade（`dxgi.reshade.dll` / `d3d12.reshade.dll`）不能共存：ReShade 的 D3D12
挂点会覆盖 Overtone 的 Present 路径，日志中 Overtone 仍注入并加载 Mod，但不再
记录任何帧、不接管窗口，衣柜/Home 面板无反应；ReShade 侧 DLSS5 面板仍正常。
同时，游戏被强杀或异常退出后 `%LOCALAPPDATA%\Overtone\dxgi-runs.txt` 会留下
未闭合的 `handed` 记录，Overtone 下次启动会整体停画
（`mods cannot draw: Windows' dxgi.dll stopped a run on this machine`），表现为
Overtone 与 DLSS5 都不再绘制或只剩 ReShade 面板。

本版处理：

- **Overtone 26.1231+ 新布局暂时停用 ReShade 链式与 DLSS5**：部署/启动 Overtone
  时不再写入 `d3d12.reshade.dll` / `dxgi.reshade.dll`，并清理已有的
  `dlss5-nr.addon64`、`dlss5-nr.build.json`、`nvngx_dlssnr.dll`、
  `renodx-mfgunlock.addon64` 及相关冲突插件，Overtone 回到纯原版运行时布局；
  等上游修复共存问题后再恢复 DLSS5。旧版 `dxgi.dll` 宿主布局保持原有行为。
- **启动前清理失效的 `dxgi-runs.txt` 记录**：只移除进程已退出且没有
  `presented` / `ended` 标记的 `handed` 残条，保留健康记录与仍在运行的游戏记录，
  避免 Overtone 因上次强杀记录永久停画。
- 保留 0.6.21 的修复：Overtone 26.1231 更新识别、运行时预检/补齐、
  `target is held` / `occupant_changed` / `foreign_occupant` 自动恢复、
  污染基线清理、原生 GLB Mod 导入。

## 验证

- 单元测试：712 个全部通过（新增 stale `dxgi-runs.txt` 清理 3 项，更新
  Overtone 26.1231 链式停用测试）。
- 真机验证：
  - 清理用户 `%LOCALAPPDATA%\Overtone\dxgi-runs.txt` 中残留的 `handed 19804` 后，
    Overtone 26.1231 正常记录帧与 `overlay made`，衣柜面板恢复；
  - 确认 26.1231 新布局下加载 ReShade（无论 `d3d12.reshade.dll` 还是
    `dxgi.dll`/`dxgi.reshade.dll`）都会导致 Overtone 不再出现
    `window was subclassed` 与帧日志；移除链式文件后 Overtone 帧与 overlay
    恢复正常；
  - 旧版 26.1224 `dxgi.dll` 宿主 + `dxgi.reshade.dll` + DLSS5 仍可共存（但该
    运行时无法读取 Timbre 26.1231 写出的 export 36 Mod 描述，因此不采用降级）。
- 版本号 0.6.22，补丁包只替换 `WuWaLauncher-Standard.exe`；补丁 zip SHA-256
  `d030eac8108e38aebf9e1fe4523e2af1cb4f283b9a3f4e08f767f65a68e59a0d`，
  exe SHA-256 `3c54653feb74a9acbdd6aa67d6da560942657c23507e438c46c7f6049d34c5dc`，
  已发布到隔离更新服务器（manifest `version=0.6.22`）。
